"""Loads the price list and the prepared locations into the database.

Everything is checked before anything is written, and it is written in one transaction: an import either applies
completely or changes nothing. Importing the same files again changes nothing.
"""

import csv
import hashlib
import io
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import median

from django.db import connection, transaction

from .models import ImportRun, Station
from .states import CANADIAN_CODES, US_CODES

PRICE_COLUMNS = ("OPIS Truckstop ID", "Truckstop Name", "Address", "City", "State", "Rack ID", "Retail Price")
LOCATION_COLUMNS = ("station_id", "latitude", "longitude", "precision", "matched")

# Dollars per gallon. Anything outside is a typing error, not a price.
MIN_PRICE, MAX_PRICE = Decimal(1), Decimal(15)
# A file that would remove more than this share of the stations is probably incomplete.
MAX_REMOVED_SHARE = 0.2

_CENT_HUNDREDTH = Decimal("0.0001")
_FIELDS = (
    "name", "address", "city", "state", "price", "price_min", "price_max", "price_count", "latitude", "longitude",
    "precision",
)  # fmt: skip


class ImportFailed(Exception):
    """The files are not safe to import. The message says why."""


@dataclass(frozen=True, slots=True)
class PricedStation:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    prices: tuple[Decimal, ...]


@dataclass(frozen=True, slots=True)
class PriceList:
    stations: tuple[PricedStation, ...]
    canadian_stations: int
    rows: int


@dataclass(frozen=True, slots=True)
class Result:
    created: int
    updated: int
    removed: int
    unchanged: int
    canadian: int
    precision: dict[str, int]

    @property
    def changed(self) -> bool:
        return bool(self.created or self.updated or self.removed)


def clean(text: str) -> str:
    return " ".join(text.split())


def _rows(text: str, columns: tuple[str, ...], name: str) -> list[tuple[int, dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(text, newline=""))
    missing = [column for column in columns if column not in (reader.fieldnames or [])]
    if missing:
        raise ImportFailed(f"{name}: missing columns: {', '.join(missing)}")
    rows = []
    for row in reader:
        if None in row or None in row.values():
            raise ImportFailed(f"{name}, line {reader.line_num}: wrong number of columns")
        rows.append((reader.line_num, row))
    if not rows:
        raise ImportFailed(f"{name}: no rows")
    return rows


def read_prices(text: str) -> PriceList:
    """Merges the rows of each station and leaves out Canada."""
    names: dict[int, tuple[str, str, str, str]] = {}
    prices: dict[int, list[Decimal]] = defaultdict(list)
    seen: set[tuple[str, ...]] = set()
    canadian: set[str] = set()
    rows = _rows(text, PRICE_COLUMNS, "Price list")

    for line, row in rows:
        cells = tuple(clean(row[column]) for column in PRICE_COLUMNS)
        station_id, name, address, city, state, _, price_text = cells
        where = f"Price list, line {line}"
        if state in CANADIAN_CODES:
            canadian.add(station_id)
            continue
        if state not in US_CODES:
            raise ImportFailed(f"{where}: unknown state {state!r}")
        if not (station_id.isascii() and station_id.isdigit()):
            raise ImportFailed(f"{where}: bad station ID {station_id!r}")
        if not (name and address and city):
            raise ImportFailed(f"{where}: name, address and city are required")
        try:
            price = Decimal(price_text)
        except InvalidOperation:
            raise ImportFailed(f"{where}: bad price {price_text!r}") from None
        if not (price.is_finite() and MIN_PRICE <= price <= MAX_PRICE):
            raise ImportFailed(f"{where}: price {price_text} is not between {MIN_PRICE} and {MAX_PRICE}")
        if cells in seen:  # the same row twice must not weigh twice
            continue
        seen.add(cells)

        opis_id = int(station_id)
        # The list spells some names in several ways ("PILOT #1243"); the first is kept.
        first = names.setdefault(opis_id, (name, address, city, state))
        if first[1:] != (address, city, state):
            raise ImportFailed(f"{where}: station {opis_id} appears with two different addresses")
        prices[opis_id].append(price)

    stations = tuple(PricedStation(key, *names[key], tuple(prices[key])) for key in sorted(names))
    return PriceList(stations, len(canadian), len(rows))


def read_locations(text: str) -> dict[int, tuple[float | None, float | None, str]]:
    locations: dict[int, tuple[float | None, float | None, str]] = {}
    for line, row in _rows(text, LOCATION_COLUMNS, "Locations"):
        try:
            precision = Station.Precision(row["precision"]).value
            if precision == Station.Precision.MISSING:
                locations[int(row["station_id"])] = (None, None, precision)
            else:
                position = float(row["latitude"]), float(row["longitude"])
                locations[int(row["station_id"])] = (*position, precision)
        except ValueError as exc:
            raise ImportFailed(f"Locations, line {line}: {exc}") from None
    return locations


def _money(value: Decimal) -> Decimal:
    return value.quantize(_CENT_HUNDREDTH)


def _build(priced: PricedStation, location: tuple[float | None, float | None, str]) -> Station:
    latitude, longitude, precision = location
    return Station(
        opis_id=priced.opis_id,
        name=priced.name,
        address=priced.address,
        city=priced.city,
        state=priced.state,
        price=_money(median(priced.prices)),
        price_min=_money(min(priced.prices)),
        price_max=_money(max(priced.prices)),
        price_count=len(priced.prices),
        latitude=latitude,
        longitude=longitude,
        precision=precision,
    )


def import_files(prices_path: Path, locations_path: Path, *, allow_removals: bool = False) -> Result:
    prices_bytes, locations_bytes = prices_path.read_bytes(), locations_path.read_bytes()
    try:
        price_list = read_prices(prices_bytes.decode("utf-8-sig"))
        locations = read_locations(locations_bytes.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise ImportFailed(f"The files must be UTF-8 text: {exc}") from None

    # A station with no location row is new since the locations were prepared. It is imported, and visibly missing.
    unknown = (None, None, Station.Precision.MISSING.value)
    wanted = {s.opis_id: _build(s, locations.get(s.opis_id, unknown)) for s in price_list.stations}

    with transaction.atomic():
        if connection.vendor == "postgresql":
            # Two imports at once wait for each other. Reading stations stays possible.
            with connection.cursor() as cursor:
                cursor.execute("LOCK TABLE stations_station IN SHARE ROW EXCLUSIVE MODE")
        existing = {station.opis_id: station for station in Station.objects.all()}
        removed = existing.keys() - wanted.keys()
        if existing and len(removed) / len(existing) > MAX_REMOVED_SHARE and not allow_removals:
            raise ImportFailed(
                f"This would remove {len(removed)} of {len(existing)} stations. "
                "If that is right, run it again with --allow-removals."
            )
        created = [station for key, station in wanted.items() if key not in existing]
        updated = []
        for key, old in existing.items():
            new = wanted.get(key)
            if new and any(getattr(old, field) != getattr(new, field) for field in _FIELDS):
                new.pk = old.pk
                updated.append(new)

        Station.objects.filter(opis_id__in=removed).delete()
        Station.objects.bulk_create(created, batch_size=1000)
        Station.objects.bulk_update(updated, _FIELDS, batch_size=500)

        precision = dict.fromkeys(Station.Precision.values, 0)
        for station in wanted.values():
            precision[station.precision] += 1
        result = Result(
            created=len(created),
            updated=len(updated),
            removed=len(removed),
            unchanged=len(wanted) - len(created) - len(updated),
            canadian=price_list.canadian_stations,
            precision=precision,
        )
        if result.changed:
            ImportRun.objects.create(
                prices_sha256=hashlib.sha256(prices_bytes).hexdigest(),
                locations_sha256=hashlib.sha256(locations_bytes).hexdigest(),
                created=result.created,
                updated=result.updated,
                removed=result.removed,
                total=len(wanted),
            )
    return result

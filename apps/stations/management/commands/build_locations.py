"""Rebuilds station_locations.csv, places.csv and usa_outline.json in data/ from public sources.

Run by a developer when the price list gains stations, never by a server: the results are committed, so the API
needs none of these sources. Sources and licences are in data/README.md.
"""

import csv
import io
import json
import math
import re
import struct
import urllib.parse
import urllib.request
import zipfile
from argparse import ArgumentParser
from collections import Counter, defaultdict
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.stations.importer import ImportFailed, read_prices
from apps.stations.locate import Exit, ExitMap, Gazetteer, Point, Source, highway_keys, locate, miles_between, town_key
from apps.stations.states import US_CODES, US_STATES

CENSUS = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2026_Gazetteer/2026_Gaz_{}_national.zip"
USGS = "https://prd-tnm.s3.amazonaws.com/StagedProducts/GeographicNames/DomesticNames/DomesticNames_National_Text.zip"
OVERPASS = "https://overpass-api.de/api/interpreter"
OUTLINE = "https://www2.census.gov/geo/tiger/GENZ2025/shp/cb_2025_us_nation_5m.zip"
EXITS_QUERY = """[out:json][timeout:600][maxsize:1500000000];
area["ISO3166-1"="US"][admin_level=2]->.usa;
node[highway=motorway_junction][ref](area.usa)->.exits;
.exits out body qt;
way(bn.exits)[highway~"^(motorway|trunk)$"][ref];
out body qt;"""

# The kind of place that Census appends to a name: "Tomah city", "Milford city (balance)".
_KIND = re.compile(
    r"\s+(?:city and borough|consolidated government|metropolitan government|metro government|unified government"
    r"|urban county|city|town|village|borough|CDP|municipality|charter township|township|plantation|CCD|UT"
    r"|location|grant|gore|purchase)?(?:\s*\(balance\))?$"
)
_CENSUS_UNINCORPORATED = "57"


def census_name(name: str) -> str:
    return _KIND.sub("", name)


def _table(text: str) -> Iterator[dict[str, str]]:
    for row in csv.DictReader(io.StringIO(text), delimiter="|", quoting=csv.QUOTE_NONE):
        yield {(key or "").strip(): (value or "").strip() for key, value in row.items() if key}


def town_center(name: str, row: dict[str, str], centers: Gazetteer) -> Point:
    """Census gives the middle of a city's area, water included: for San Francisco that is 30 miles out at sea.

    So a city with much water gets the centre that USGS lists, unless that is too far away to be the same town.
    """
    middle = float(row["INTPTLAT"]), float(row["INTPTLONG"])
    land, water = float(row["ALAND_SQMI"]), float(row["AWATER_SQMI"])
    if water < 0.3 * land:
        return middle
    radius = math.sqrt((land + water) / math.pi)
    listed = [town.point for town in centers.find(name, row["USPS"])]
    center = min(listed, key=lambda point: miles_between(point, middle), default=middle)
    return center if miles_between(center, middle) <= 4 * radius else middle


def add_census(towns: Gazetteer, text: str, centers: Gazetteer, *, townships: bool) -> None:
    for row in _table(text):
        if townships:
            source = Source.CENSUS_TOWNSHIP
        elif row["LSAD"] == _CENSUS_UNINCORPORATED:
            source = Source.CENSUS_UNINCORPORATED
        else:
            source = Source.CENSUS_CITY
        if row["USPS"] in US_CODES:
            name = census_name(row["NAME"])
            towns.add(name, row["USPS"], town_center(name, row, centers), source)


def add_usgs(towns: Gazetteer, text: str) -> None:
    for row in _table(text):
        state = US_STATES.get(row["state_name"])
        point = float(row["prim_lat_dec"] or 0), float(row["prim_long_dec"] or 0)
        # Some entries have no position, written as 0, 0. Some are ghost towns, still useful as a landmark.
        if state and row["feature_class"] == "Populated Place" and point[0]:
            towns.add(row["feature_name"].removesuffix(" (historical)"), state, point, Source.USGS_PLACE)


def read_exits(text: str) -> list[Exit]:
    elements = json.loads(text)["elements"]
    highways: dict[int, set[str]] = defaultdict(set)
    for way in elements:
        if way["type"] == "way":
            for node in way["nodes"]:
                highways[node] |= highway_keys(way["tags"]["ref"].replace(";", " ; "))
    return [
        Exit(node["tags"]["ref"], frozenset(highways[node["id"]]), (node["lat"], node["lon"]))
        for node in sorted(elements, key=lambda element: int(element["id"]))
        if node["type"] == "node"
    ]


def read_outline(shapefile: bytes) -> list[list[Point]]:
    """The rings of the one shape in the file, without the territories. Format: ESRI Shapefile, type 5."""
    ring_count, point_count = struct.unpack_from("<2i", shapefile, 144)
    starts = (*struct.unpack_from(f"<{ring_count}i", shapefile, 152), point_count)
    values = struct.unpack_from(f"<{2 * point_count}d", shapefile, 152 + 4 * ring_count)
    points = [(round(lat, 4), round(lon, 4)) for lon, lat in zip(values[::2], values[1::2], strict=True)]
    rings = [points[a:b] for a, b in pairwise(starts)]
    return [ring for ring in rings if in_a_state(*ring[0])]


def in_a_state(latitude: float, longitude: float) -> bool:
    """Territories lie south of Hawaii, or for the Northern Marianas far west of Alaska."""
    return latitude > 18.85 and (longitude < -66 or longitude > 170)


class Command(BaseCommand):
    help = "Developers only: downloads public map data and works out where each station is."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("--downloads", type=Path, default=settings.BASE_DIR / ".downloads")
        parser.add_argument("--data", type=Path, default=settings.BASE_DIR / "data")

    def handle(self, *args: Any, **options: Any) -> None:
        downloads, data = options["downloads"], options["data"]
        downloads.mkdir(exist_ok=True)
        try:
            price_list = read_prices((data / "fuel_prices.csv").read_text(encoding="utf-8-sig"))
        except (ImportFailed, OSError) as exc:
            raise CommandError(str(exc)) from exc

        towns = Gazetteer()
        with (data / "town_fixes.csv").open(encoding="utf-8", newline="") as file:
            for row in csv.DictReader(file):
                point = float(row["latitude"]), float(row["longitude"])
                towns.add(row["name"], row["state"], point, Source.CHECKED_BY_HAND)
        usgs = self._zip_text(downloads / "usgs_names.zip", USGS)
        centers = Gazetteer()
        add_usgs(centers, usgs)
        for kind in ("place", "cousubs"):
            text = self._zip_text(downloads / f"census_{kind}.zip", CENSUS.format(kind))
            add_census(towns, text, centers, townships=kind == "cousubs")
        add_usgs(towns, usgs)
        exits = ExitMap(
            read_exits(self._download(downloads / "osm_exits.json", OVERPASS, EXITS_QUERY).read_text("utf-8"))
        )

        found: Counter[str] = Counter()
        with (data / "station_locations.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerow(("station_id", "latitude", "longitude", "precision", "matched"))
            for station in price_list.stations:
                place = locate(station.address, station.city, station.state, towns, exits)
                position = [f"{value:.5f}" for value in place.point] if place.point else ["", ""]
                writer.writerow((station.opis_id, *position, place.precision, place.matched))
                found[place.precision] += 1
        with (data / "places.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerow(("name", "state", "latitude", "longitude", "key"))
            places = sorted(towns.places(), key=lambda town: (town.state, town.name, town.point))
            # The key is stored because working out 168,000 of them would slow every start of the API.
            writer.writerows(
                (t.name, t.state, f"{t.point[0]:.4f}", f"{t.point[1]:.4f}", town_key(t.name)) for t in places
            )
        with zipfile.ZipFile(self._download(downloads / "census_outline.zip", OUTLINE)) as archive:
            shape = archive.read(next(name for name in archive.namelist() if name.endswith(".shp")))
        rings = read_outline(shape)
        (data / "usa_outline.json").write_text(json.dumps(rings, separators=(",", ":")) + "\n", encoding="utf-8")
        self.stdout.write(f"Stations: {dict(found)}. Places: {len(places)}.")

    def _download(self, path: Path, url: str, query: str | None = None) -> Path:
        if not path.exists():
            self.stdout.write(f"Downloading {path.name}")
            body = urllib.parse.urlencode({"data": query}).encode() if query else None
            request = urllib.request.Request(url, body, {"User-Agent": "fuelroute-data-build/1.0"})  # noqa: S310
            with urllib.request.urlopen(request, timeout=660) as response:  # noqa: S310  # nosec B310
                content = response.read()
            path.write_bytes(content)
        return path

    def _zip_text(self, path: Path, url: str) -> str:
        with zipfile.ZipFile(self._download(path, url)) as archive:
            name = next(name for name in archive.namelist() if name.endswith(".txt"))
            return archive.read(name).decode("utf-8-sig")

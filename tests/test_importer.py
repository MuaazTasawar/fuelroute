"""The import, the database rules behind it, and the in-memory copy that servers use."""

import io
import threading
from decimal import Decimal
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.db import IntegrityError, OperationalError, connection, transaction
from django.test import Client
from pytest_django import DjangoAssertNumQueries

from apps.stations import importer, index
from apps.stations.importer import ImportFailed, import_files, read_locations, read_prices
from apps.stations.models import ImportRun, Station

HEADER = "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
LOCATIONS = "station_id,latitude,longitude,precision,matched\n"


def row(station: object = 7, price: object = "3.10", state: str = "OK", city: str = "Tulsa", name: str = "STOP") -> str:
    return f"{station},{name},US-75,{city},{state},307,{price}\n"


class Files:
    def __init__(self, folder: Path) -> None:
        self.prices, self.locations = folder / "prices.csv", folder / "locations.csv"
        self.write(row(1), row(2), row(3))

    def write(self, *rows: str, locations: str | None = None) -> None:
        self.prices.write_text(HEADER + "".join(rows), encoding="utf-8")
        default = "".join(f"{n},36.1,-95.9,town,\n" for n in range(1, 21))
        self.locations.write_text(LOCATIONS + (default if locations is None else locations), encoding="utf-8")

    def load(self, **options: bool) -> importer.Result:
        return import_files(self.prices, self.locations, **options)


@pytest.fixture
def files(tmp_path: Path) -> Files:
    return Files(tmp_path)


class TestReadPrices:
    def test_rows_of_one_station_are_merged(self) -> None:
        text = HEADER + row(7, "3.0", city="Tulsa   ") + row(7, "3.4", name="STOP #7") + row(7, "3.1")
        (station,) = read_prices(text).stations
        assert (station.name, station.city) == ("STOP", "Tulsa")
        assert station.prices == (Decimal("3.0"), Decimal("3.4"), Decimal("3.1"))

    def test_identical_rows_count_once(self) -> None:
        (station,) = read_prices(HEADER + row(7, "3.0") + row(7, "3.0") + row(7, "3.4")).stations
        assert station.prices == (Decimal("3.0"), Decimal("3.4"))

    def test_canada_is_left_out_and_counted(self) -> None:
        result = read_prices(HEADER + row(1) + row(2, state="ON") + row(2, "4.0", state="ON") + row(3, state="AB"))
        assert [s.opis_id for s in result.stations] == [1]
        assert result.canadian_stations == 2

    @pytest.mark.parametrize(
        ("rows", "message"),
        [
            (row(state="ZZ"), "line 2: unknown state 'ZZ'"),
            (row() + row("x7"), "line 3: bad station ID 'x7'"),
            (row(price="free"), "line 2: bad price 'free'"),
            (row(price="NaN"), "line 2: price NaN"),
            (row(price="0"), "line 2: price 0"),
            (row(price="-3"), "line 2: price -3"),
            (row(price="309.9"), "line 2: price 309.9"),
            (row(city=" "), "line 2: name, address and city"),
            (row(7) + row(7, city="Enid"), "line 3: station 7 appears with two different addresses"),
            ("7,STOP,US-75\n", "line 2: wrong number of columns"),
            ("7,STOP,US-75,Tulsa,OK,307,3.1,extra\n", "line 2: wrong number of columns"),
            ("", "no rows"),
        ],
    )
    def test_bad_rows_are_refused_with_their_line(self, rows: str, message: str) -> None:
        with pytest.raises(ImportFailed, match=message):
            read_prices(HEADER + rows)

    def test_missing_column(self) -> None:
        with pytest.raises(ImportFailed, match="missing columns: Retail Price"):
            read_prices(HEADER.replace("Retail Price", "Price") + row())


@pytest.mark.parametrize("bad", ["7,x,-95,town,\n", "7,36,-95,nearby,\n", "x,36,-95,town,\n", "7,,,town,\n"])
def test_bad_locations_are_refused(bad: str) -> None:
    with pytest.raises(ImportFailed, match="Locations, line 2"):
        read_locations(LOCATIONS + bad)


@pytest.mark.django_db
class TestImport:
    def test_first_import(self, files: Files) -> None:
        files.write(row(1, "3.0"), row(1, "3.1"), row(1, "3.9"), row(2, "3.00733333"))
        result = files.load()
        assert (result.created, result.changed) == (2, True)
        first, second = Station.objects.all()
        assert (first.price, first.price_min, first.price_max, first.price_count) == (
            Decimal("3.1"),
            Decimal("3.0"),
            Decimal("3.9"),
            3,
        )
        assert second.price == Decimal("3.0073")
        run = ImportRun.objects.get()
        assert (run.created, run.total, len(run.prices_sha256)) == (2, 2, 64)

    def test_same_files_again_change_nothing(self, files: Files) -> None:
        files.load()
        before = list(Station.objects.values())
        result = files.load()
        assert (result.unchanged, result.changed) == (3, False)
        assert list(Station.objects.values()) == before
        assert ImportRun.objects.count() == 1

    def test_only_differences_are_applied(self, files: Files) -> None:
        files.write(*(row(n) for n in range(1, 11)))
        files.load()
        ids = dict(Station.objects.values_list("opis_id", "pk"))
        files.write(row(1, "4.0"), *(row(n) for n in range(2, 10)), row(11))
        result = files.load()
        assert (result.created, result.updated, result.removed, result.unchanged) == (1, 1, 1, 8)
        assert Station.objects.get(opis_id=1).price == Decimal("4.0")
        assert Station.objects.get(opis_id=1).pk == ids[1]
        assert not Station.objects.filter(opis_id=10).exists()

    def test_shrunken_file_is_refused_unless_allowed(self, files: Files) -> None:
        files.load()
        files.write(row(1))
        with pytest.raises(ImportFailed, match="remove 2 of 3 stations"):
            files.load()
        assert Station.objects.count() == 3
        assert files.load(allow_removals=True).removed == 2

    def test_station_without_a_location_is_imported_as_missing(self, files: Files) -> None:
        files.write(row(1), row(99))
        assert files.load().precision == {"exit": 0, "town": 1, "ambiguous": 0, "missing": 1}
        assert Station.objects.get(opis_id=99).latitude is None

    def test_failure_halfway_changes_nothing(self, files: Files, monkeypatch: pytest.MonkeyPatch) -> None:
        files.load()

        def broken(*args: object, **kwargs: object) -> None:
            raise OperationalError("connection lost")

        monkeypatch.setattr(Station.objects, "bulk_update", broken)
        files.write(row(1, "4.0"), row(2), row(3), row(4))
        with pytest.raises(OperationalError):
            files.load()
        assert sorted(Station.objects.values_list("opis_id", "price")) == [(n, Decimal("3.1")) for n in (1, 2, 3)]

    def test_wrong_encoding(self, files: Files) -> None:
        files.prices.write_bytes(HEADER.encode() + row(name="Stuckey\x92s").encode("latin-1"))
        with pytest.raises(ImportFailed, match="UTF-8"):
            files.load()

    @pytest.mark.parametrize(
        "changes",
        [
            {"price": 0},
            {"latitude": None},
            {"latitude": 95.0},
            {"longitude": 95.9},
            {"precision": "missing"},
        ],
    )
    def test_database_itself_refuses_nonsense(self, files: Files, changes: dict[str, object]) -> None:
        files.load()
        with pytest.raises(IntegrityError), transaction.atomic():
            Station.objects.filter(opis_id=1).update(**changes)


@pytest.mark.django_db
class TestCommand:
    def test_real_files(self) -> None:
        out = io.StringIO()
        call_command("import_stations", stdout=out)
        assert "Stations: 6626 created, 0 updated, 0 removed, 0 unchanged. 112 Canadian" in out.getvalue()
        assert "exit 3450, town 3176, ambiguous 0, missing 0" in out.getvalue()
        saginaw = Station.objects.get(opis_id=105)  # six different prices in the list
        assert (saginaw.price, saginaw.price_min, saginaw.price_max, saginaw.price_count) == (
            Decimal("3.3190"),
            Decimal("3.2690"),
            Decimal("3.4290"),
            6,
        )
        assert str(saginaw) == "TA SAGINAW I 75 TRAVEL CENTER, Bridgeport, MI"
        again = io.StringIO()
        call_command("import_stations", stdout=again)
        assert "0 created, 0 updated, 0 removed, 6626 unchanged" in again.getvalue()
        assert len(index.get_index()) == 6626

    def test_problem_is_one_clear_message(self, tmp_path: Path) -> None:
        with pytest.raises(CommandError, match="Nothing was imported"):
            call_command("import_stations", prices=tmp_path / "none.csv")


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL's locks")
def test_two_imports_at_once(files: Files) -> None:
    results: list[importer.Result | Exception] = []

    def load() -> None:
        try:
            results.append(files.load())
        except Exception as exc:
            results.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=load) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    created = sorted(r.created if isinstance(r, importer.Result) else -1 for r in results)
    assert created == [0, 0, 0, 3], results
    assert ImportRun.objects.count() == 1


@pytest.mark.django_db
class TestIndex:
    @pytest.fixture
    def clock(self, monkeypatch: pytest.MonkeyPatch) -> list[float]:
        now = [1000.0]
        monkeypatch.setattr(index.time, "monotonic", lambda: now[0])
        return now

    def test_loads_once(self, files: Files, django_assert_num_queries: DjangoAssertNumQueries) -> None:
        files.write(row(1, "3.25"), row(99))
        files.load()
        with django_assert_num_queries(2):
            loaded = index.get_index()
        with django_assert_num_queries(0):
            assert index.get_index() is loaded
        assert loaded.opis_id.tolist() == [1]  # 99 has no position, so no route can use it
        assert loaded.price.tolist() == [3.25]
        assert loaded.stations[0].opis_id == 1
        with pytest.raises(ValueError, match="read-only"):
            loaded.price[0] = 0

    def test_new_import_is_picked_up(self, files: Files, clock: list[float]) -> None:
        files.load()
        old = index.get_index()
        files.write(row(1, "4.0"), row(2), row(3))
        files.load()
        assert index.get_index() is old
        clock[0] += index.CHECK_SECONDS + 1
        assert index.get_index().price.tolist() == [4.0, 3.1, 3.1]

    def test_unchanged_data_is_not_reloaded(self, files: Files, clock: list[float]) -> None:
        files.load()
        old = index.get_index()
        clock[0] += index.CHECK_SECONDS + 1
        assert index.get_index() is old

    def test_database_outage(self, files: Files, clock: list[float], monkeypatch: pytest.MonkeyPatch) -> None:
        def broken() -> int:
            raise OperationalError

        files.load()
        old = index.get_index()
        monkeypatch.setattr(index, "_latest_version", broken)
        clock[0] += index.CHECK_SECONDS + 1
        assert index.get_index() is old
        index.reset()
        with pytest.raises(OperationalError):
            index.get_index()

    def test_empty_database(self) -> None:
        assert len(index.get_index()) == 0


@pytest.mark.django_db
def test_admin_can_look_but_not_change(files: Files, admin_client: Client) -> None:
    files.load()
    station = Station.objects.get(opis_id=1)
    assert admin_client.get("/admin/stations/station/?q=Tulsa").status_code == 200
    assert admin_client.get("/admin/stations/importrun/").status_code == 200
    assert str(ImportRun.objects.get()).endswith("3 stations")
    assert admin_client.get("/admin/stations/station/add/").status_code == 403
    assert admin_client.post(f"/admin/stations/station/{station.pk}/change/", {"price": 1}).status_code == 403
    assert admin_client.post(f"/admin/stations/station/{station.pk}/delete/", {"post": "yes"}).status_code == 403

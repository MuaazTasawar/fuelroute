"""Finding stations from their addresses, and the committed result."""

import csv
import io
import json
import struct
import zipfile
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import CommandError, call_command

from apps.stations.locate import (
    Exit,
    ExitMap,
    Gazetteer,
    Source,
    highway_keys,
    locate,
    miles_between,
    parse_address,
    town_key,
)
from apps.stations.management.commands import build_locations
from apps.stations.states import CANADIAN_CODES, US_CODES, US_STATES

DATA = settings.BASE_DIR / "data"


class TestDistance:
    def test_known_distance(self) -> None:
        # New York to Los Angeles, great circle
        assert miles_between((40.7128, -74.0060), (34.0522, -118.2437)) == pytest.approx(2446, abs=3)

    def test_zero(self) -> None:
        assert miles_between((40.0, -80.0), (40.0, -80.0)) == 0


class TestTownKey:
    @pytest.mark.parametrize(
        ("one", "other"),
        [
            ("St. Mary's", "SAINT MARYS"),
            ("Mc Calla", "McCalla"),
            ("Ft Worth", "Fort Worth"),
            ("Cañon City", "Canon City"),
            ("Winston-Salem", "Winston Salem"),
            ("  Big   Cabin ", "Big Cabin"),
        ],
    )
    def test_same_town(self, one: str, other: str) -> None:
        assert town_key(one) == town_key(other)

    def test_different_towns(self) -> None:
        assert town_key("West Memphis") != town_key("Memphis")


class TestAddress:
    """Every address here is copied from the price list."""

    @pytest.mark.parametrize(
        ("address", "highways", "exits"),
        [
            ("I-44, EXIT 283 & US-69", {"I-44", "US-69"}, ("283",)),
            ("I-75, EXIT 144-B", {"I-75"}, ("144B",)),
            ("I-94, EXIT 15 B", {"I-94"}, ("15B",)),
            ("I-12, EXIT 10 AT MILE 10", {"I-12"}, ("10",)),
            ("I-90 & 94 EXIT 79", {"I-90", "I-94"}, ("79",)),
            ("I-80/94, EXIT 2", {"I-80", "I-94"}, ("2",)),
            ("I-476,  EXIT 35/95", {"I-476"}, ("35", "95")),
            ("I-90, EXIT B3 & SR-22", {"I-90", "SR-22"}, ("B3",)),
            ("I-90, EXIT MM29", {"I-90"}, ("29",)),
            ("I-10 EXIT, 139", {"I-10"}, ("139",)),
            ("I-4, EXIT-55", {"I-4"}, ("55",)),
            ("I-35, Exit 220", {"I-35"}, ("220",)),
            ("I-76/I-70, EXIT 146 & I-99/US-220 EXIT 1", {"I-76", "I-70", "I-99", "US-220"}, ("146", "1")),
            ("I-35, EXIT 193 & SR 106", {"I-35", "SR-106"}, ("193",)),
            ("US-20/US-16", {"US-20", "US-16"}, ()),
            ("I-65, RAYMOND EXIT", {"I-65"}, ()),
        ],
    )
    def test_real_addresses(self, address: str, highways: set[str], exits: tuple[str, ...]) -> None:
        parsed = parse_address(address)
        assert parsed.highways == highways
        assert parsed.exits == exits

    def test_map_and_price_list_spellings_agree(self) -> None:
        assert highway_keys("I 90 ; I 94 ; IL 47") == {"I-90", "I-94", "SR-47"}


class TestGazetteer:
    def test_city_wins_over_hamlet_of_the_same_name(self) -> None:
        towns = Gazetteer()
        towns.add("Marion", "IN", (39.6, -85.8), Source.USGS_PLACE)
        towns.add("Marion", "IN", (40.55, -85.66), Source.CENSUS_CITY)
        assert [town.point for town in towns.find("MARION", "IN")] == [(40.55, -85.66), (39.6, -85.8)]
        assert not towns.is_ambiguous("Marion", "IN")

    def test_same_town_in_two_lists_counts_once(self) -> None:
        towns = Gazetteer()
        towns.add("Salina", "KS", (38.84, -97.61), Source.CENSUS_CITY)
        towns.add("Salina", "KS", (38.85, -97.62), Source.USGS_PLACE)
        assert len(towns.find("Salina", "KS")) == 1

    def test_two_equal_towns_are_ambiguous(self) -> None:
        towns = Gazetteer()
        towns.add("Liberty", "PA", (41.56, -77.11), Source.USGS_PLACE)
        towns.add("Liberty", "PA", (40.32, -79.86), Source.USGS_PLACE)
        assert towns.is_ambiguous("Liberty", "PA")
        assert not towns.is_ambiguous("Nowhere", "PA")

    def test_places_leave_out_repeated_hamlets_but_keep_repeated_cities(self) -> None:
        towns = Gazetteer()
        for source, name in ((Source.USGS_PLACE, "Hamlet"), (Source.CENSUS_CITY, "City")):
            towns.add(name, "PA", (41.5, -77.1), source)
            towns.add(name, "PA", (40.3, -79.8), source)
        assert [town.name for town in towns.places()] == ["City", "City"]


class TestLocate:
    @pytest.fixture
    def towns(self) -> Gazetteer:
        towns = Gazetteer()
        towns.add("Jarrell", "TX", (30.82, -97.60), Source.CENSUS_CITY)
        towns.add("Mesquite", "TX", (26.40, -98.60), Source.CENSUS_CITY)
        towns.add("Mesquite", "TX", (32.77, -96.60), Source.CENSUS_CITY)
        return towns

    @staticmethod
    def exits(*items: tuple[str, set[str], tuple[float, float]]) -> ExitMap:
        return ExitMap(Exit(number, frozenset(highways), point) for number, highways, point in items)

    def test_exit_on_the_right_highway(self, towns: Gazetteer) -> None:
        exits = self.exits(("271", {"US-79"}, (30.82, -97.61)), ("271", {"I-35"}, (30.80, -97.62)))
        place = locate("I-35,  EXIT 271", "Jarrell", "TX", towns, exits)
        assert (place.point, place.precision, place.matched) == ((30.80, -97.62), "exit", "I-35 exit 271")

    def test_exit_far_from_the_town_is_not_believed(self, towns: Gazetteer) -> None:
        place = locate("I-35, EXIT 271", "Jarrell", "TX", towns, self.exits(("271", {"I-35"}, (31.3, -97.6))))
        assert (place.point, place.precision) == ((30.82, -97.60), "town")

    def test_letter_may_be_missing_on_either_side(self, towns: Gazetteer) -> None:
        with_letter = self.exits(("271A;271B", {"I-35"}, (30.80, -97.62)))
        without = self.exits(("271", {"I-35"}, (30.80, -97.62)))
        assert locate("I-35, EXIT 271", "Jarrell", "TX", towns, with_letter).precision == "exit"
        assert locate("I-35, EXIT 271-B", "Jarrell", "TX", towns, without).precision == "exit"

    def test_exit_tells_two_towns_of_one_name_apart(self, towns: Gazetteer) -> None:
        exits = self.exits(("52B", {"I-30"}, (32.78, -96.70)))
        assert locate("I-30, EXIT 52B", "Mesquite", "TX", towns, exits).point == (32.78, -96.70)
        assert locate("US-80", "Mesquite", "TX", towns, exits).precision == "ambiguous"

    def test_exit_on_an_unnamed_highway_must_be_close_to_the_best_town(self, towns: Gazetteer) -> None:
        near = self.exits(("271", set(), (30.83, -97.61)))
        further = self.exits(("271", set(), (30.92, -97.60)))
        second_town = self.exits(("52", set(), (32.77, -96.60)))
        assert locate("I-35, EXIT 271", "Jarrell", "TX", towns, near).precision == "exit"
        assert locate("I-35, EXIT 271", "Jarrell", "TX", towns, further).precision == "town"
        assert locate("I-30, EXIT 52", "Mesquite", "TX", towns, second_town).precision == "ambiguous"

    def test_unknown_town_is_missing_not_guessed(self, towns: Gazetteer) -> None:
        place = locate("I-35, EXIT 271", "Nowhere", "TX", towns, self.exits(("271", {"I-35"}, (30.8, -97.6))))
        assert (place.point, place.precision) == (None, "missing")


class TestBuildCommand:
    """The whole command on tiny copies of the four downloads. Nothing here may reach the network."""

    @pytest.fixture
    def folders(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
        def no_network(*args: object, **kwargs: object) -> None:
            raise AssertionError("the test tried to use the network")

        monkeypatch.setattr(build_locations.urllib.request, "urlopen", no_network)
        downloads, data = tmp_path / "downloads", tmp_path / "data"
        downloads.mkdir()
        data.mkdir()

        def zipped(name: str, *lines: str) -> None:
            with zipfile.ZipFile(downloads / name, "w") as archive:
                archive.writestr("table.txt", "\n".join(lines))

        zipped(
            "census_place.zip",
            "USPS|NAME|LSAD|ALAND_SQMI|AWATER_SQMI|INTPTLAT|INTPTLONG   ",
            "TX|Jarrell city|25|3|0|30.82|-97.60",
            "OH|Milford city (balance)|25|4|0.1|39.17|-84.29",
            "PR|San Juan zona urbana|62|9|9|18.4|-66.1",
            "PA|Exton CDP|57|3|0|40.03|-75.63",
            "CA|Bayside city|25|47|185|37.73|-123.03",
            "CA|Dryland city|25|47|1|36.00|-119.00",
            "CA|Farland city|25|1|1|35.00|-118.00",
        )
        zipped(
            "census_cousubs.zip",
            "USPS|NAME|ALAND_SQMI|AWATER_SQMI|INTPTLAT|INTPTLONG",
            "NJ|Clinton township|30|1|40.6|-74.8",
        )
        zipped(
            "usgs_names.zip",
            "feature_name|feature_class|state_name|prim_lat_dec|prim_long_dec",
            'Old "Town (historical)|Populated Place|Nevada|38.0|-117.0',
            "Lost Town|Populated Place|Nevada|0.0|0.0",
            "Some Creek|Stream|Nevada|38.0|-117.0",
            "Bayside|Populated Place|California|37.78|-122.42",
            "Dryland|Populated Place|California|36.10|-119.00",
            "Farland|Populated Place|California|35.50|-118.00",
        )
        node = {"type": "node", "id": 7, "lat": 30.80, "lon": -97.62, "tags": {"ref": "271"}}
        square = [(-100.0, 40.0), (-100.0, 41.0), (-99.0, 41.0), (-99.0, 40.0), (-100.0, 40.0)]
        puerto_rico = [(-66.5, 18.0), (-66.5, 18.4), (-66.0, 18.4), (-66.5, 18.0)]
        points = [value for point in square + puerto_rico for value in point]
        shape = b"\0" * 144 + struct.pack("<2i2i18d", 2, 9, 0, 5, *points)
        with zipfile.ZipFile(downloads / "census_outline.zip", "w") as archive:
            archive.writestr("outline.shp", shape)
        way = {"type": "way", "id": 9, "nodes": [6, 7], "tags": {"ref": "I 35;US 79"}}
        (downloads / "osm_exits.json").write_text(json.dumps({"elements": [node, way]}))
        (data / "town_fixes.csv").write_text("name,state,latitude,longitude,note\nPinned,WV,38.2,-80.85,why\n")
        (data / "fuel_prices.csv").write_text(
            "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
            '44,A,"I-35,  EXIT 271",Jarrell  ,TX,1,2.9\n'
            "45,B,US-19,Pinned,WV,1,3.1\n"
            "46,C,US-6,Lost Town,NV,1,3.1\n"
        )
        return downloads, data

    def test_builds_both_files(self, folders: tuple[Path, Path]) -> None:
        downloads, data = folders
        out = io.StringIO()
        call_command("build_locations", downloads=downloads, data=data, stdout=out)
        assert (data / "station_locations.csv").read_text().splitlines() == [
            "station_id,latitude,longitude,precision,matched",
            "44,30.80000,-97.62000,exit,I-35 exit 271",
            '45,38.20000,-80.85000,town,"Pinned, WV"',
            "46,,,missing,",
        ]
        with (data / "places.csv").open(newline="") as file:
            rows = list(csv.DictReader(file))
        assert [(row["name"], row["state"]) for row in rows] == [
            ("Bayside", "CA"),
            ("Dryland", "CA"),
            ("Farland", "CA"),
            ("Clinton", "NJ"),
            ('Old "Town', "NV"),
            ("Milford", "OH"),
            ("Exton", "PA"),
            ("Jarrell", "TX"),
            ("Pinned", "WV"),
        ]
        assert [row["latitude"] for row in rows[:3]] == [
            "37.7800",  # mostly water: the town centre, not the middle of the bay
            "36.0000",  # mostly land: the middle is fine
            "35.0000",  # the other list means a different town, 35 miles away
        ]
        rings = json.loads((data / "usa_outline.json").read_text())
        assert rings == [[[40, -100], [41, -100], [41, -99], [40, -99], [40, -100]]]  # Puerto Rico is left out

    def test_downloads_once(self, folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
        downloads, data = folders
        saved = (downloads / "osm_exits.json").read_bytes()
        (downloads / "osm_exits.json").unlink()
        requests = []

        def urlopen(request: object, timeout: float) -> io.BytesIO:
            requests.append(request)
            return io.BytesIO(saved)

        monkeypatch.setattr(build_locations.urllib.request, "urlopen", urlopen)
        for _ in range(2):
            call_command("build_locations", downloads=downloads, data=data, stdout=io.StringIO())
        assert len(requests) == 1

    def test_bad_price_list_stops_it(self, folders: tuple[Path, Path]) -> None:
        downloads, data = folders
        (data / "fuel_prices.csv").write_text("wrong\n1\n")
        with pytest.raises(CommandError, match="missing columns"):
            call_command("build_locations", downloads=downloads, data=data)


class TestCommittedFiles:
    @staticmethod
    def stations() -> list[dict[str, str]]:
        with (DATA / "station_locations.csv").open(encoding="utf-8", newline="") as file:
            return list(csv.DictReader(file))

    def test_every_station_has_a_position(self) -> None:
        stations = self.stations()
        assert len(stations) == 6626
        assert len({row["station_id"] for row in stations}) == 6626
        assert {row["precision"] for row in stations} == {"exit", "town"}

    @pytest.mark.parametrize(
        ("station_id", "point"),
        [
            # Positions of the real truck stops, looked up separately from the code that placed them.
            ("20", (32.94, -112.73)),  # Gila Bend, AZ
            ("49", (38.96, -85.84)),  # Seymour, IN
            ("195", (35.15, -90.15)),  # West Memphis, AR
        ],
    )
    def test_known_stations(self, station_id: str, point: tuple[float, float]) -> None:
        row = next(row for row in self.stations() if row["station_id"] == station_id)
        assert miles_between((float(row["latitude"]), float(row["longitude"])), point) < 5

    def test_places_cover_big_cities_and_hamlets(self) -> None:
        with (DATA / "places.csv").open(encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
        places = {(row["name"], row["state"]) for row in rows}
        assert all(row["key"] == town_key(row["name"]) for row in rows)
        wanted = {("New York", "NY"), ("Los Angeles", "CA"), ("Chicago", "IL"), ("Washington", "DC")}
        assert wanted | {("Breezewood", "PA"), ("Raphine", "VA")} <= places
        assert {state for _, state in places} == US_CODES

    @pytest.mark.parametrize(
        ("name", "state", "center"),
        [
            ("San Francisco", "CA", (37.7793, -122.4193)),
            ("New Orleans", "LA", (29.9546, -90.0751)),
            ("Galveston", "TX", (29.3013, -94.7977)),
            ("Corpus Christi", "TX", (27.8006, -97.3964)),
            ("Boston", "MA", (42.3601, -71.0589)),
            ("Portland", "ME", (43.6591, -70.2568)),
        ],
    )
    def test_cities_by_the_water_are_on_land(self, name: str, state: str, center: tuple[float, float]) -> None:
        with (DATA / "places.csv").open(encoding="utf-8", newline="") as file:
            row = next(row for row in csv.DictReader(file) if (row["name"], row["state"]) == (name, state))
        assert miles_between((float(row["latitude"]), float(row["longitude"])), center) < 1.5


def test_state_codes() -> None:
    assert len(US_STATES) == len(US_CODES) == 51
    assert not US_CODES & CANADIAN_CODES

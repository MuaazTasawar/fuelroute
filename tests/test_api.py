"""The route endpoint from the outside: what it returns, what it refuses and what it costs in outside calls."""

import json
import logging
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import jsonschema
import pytest
from django.conf import settings
from django.core.cache import cache
from django.db import OperationalError
from django.test import Client
from django.urls import resolve as resolve_url
from drf_spectacular.generators import SchemaGenerator

from apps.api import views
from apps.api.serializers import TripSerializer
from apps.common.errors import Problem
from apps.places.gazetteer import resolve
from apps.stations.models import ImportRun, Station
from tests.conftest import Outside
from tests.test_places import CENSUS, WACKER, match
from tests.test_routing import OSRM, encode, osrm_answer

URL = "/api/v1/routes/"
CHICAGO, DENVER = "Chicago, IL", "Denver, CO"
MILES = 1000.0
LINE = [(40.0, -87.0 - n * 0.18) for n in range(101)]  # due west, so 1% of the way is 10 miles


def post(client: Client, body: Any, url: str = URL) -> Any:
    return client.post(url, body if isinstance(body, str) else json.dumps(body), content_type="application/json")


@pytest.fixture
def stations(db: None) -> None:
    """Three stations on the way, at miles 300, 450 and 700."""
    for number, share, price, precision in ((1, 30, "3.5", "exit"), (2, 45, "3.0", "exit"), (3, 70, "4.0", "town")):
        latitude, longitude = LINE[share]
        Station.objects.create(
            opis_id=number, name=f"STOP {number}", address=f"I-80, EXIT {number}", city="Town", state="NE",
            price=Decimal(price), price_min=Decimal(price), price_max=Decimal(price), price_count=1,
            latitude=latitude, longitude=longitude, precision=precision,
        )  # fmt: skip
    ImportRun.objects.create(created=3, updated=0, removed=0, total=3)


@pytest.fixture
def road(outside: Outside) -> Outside:
    outside.answer_json(OSRM, osrm_answer(meters=MILES * 1609.344, geometry=encode(LINE)))
    return outside


@pytest.mark.usefixtures("stations", "road")
class TestPlan:
    def test_answer(self, client: Client) -> None:
        response = post(client, {"start": CHICAGO, "finish": DENVER})
        assert response.status_code == 200
        trip = response.json()
        assert trip["start"]["label"] == CHICAGO
        summary = trip["summary"]
        assert (summary["distance_miles"], summary["duration_hours"], summary["fuel_stops"]) == (1000, 10, 2)
        assert (summary["gallons_bought"], summary["gallons_used"]) == (50, 100)
        # Mile 450: a full tank less the 5 gallons left, at $3. Mile 700: the other 5 gallons, at $4.
        assert summary["total_fuel_cost"] == 155
        # The first tank at $3.50, the average of the three stations
        assert summary["total_fuel_cost_with_starting_fuel"] == 330
        first, second = trip["fuel_stops"]
        assert (first["order"], first["station"]["id"], first["station"]["position"]) == (1, 2, "exit")
        assert (second["order"], second["station"]["id"], second["station"]["position"]) == (2, 3, "town")
        assert trip["summary"]["total_fuel_cost"] == pytest.approx(first["cost"] + second["cost"])
        assert trip["vehicle"] == {
            "range_miles": 500.0,
            "miles_per_gallon": 10.0,
            "tank_gallons": 50.0,
            "starting_fuel_gallons": 50.0,
        }

    def test_answer_matches_the_published_schema(self, client: Client) -> None:
        schema = SchemaGenerator().get_schema(request=None, public=True)
        definition = {"$ref": "#/components/schemas/Plan", "components": schema["components"]}
        jsonschema.validate(post(client, {"start": CHICAGO, "finish": DENVER}).json(), definition)
        definition["$ref"] = "#/components/schemas/Error"
        jsonschema.validate(post(client, {"start": "Chicago", "finish": DENVER}).json(), definition)

    def test_every_field_is_documented(self, client: Client) -> None:
        schemas = SchemaGenerator().get_schema(request=None, public=True)["components"]["schemas"]
        trip = post(client, {"start": CHICAGO, "finish": DENVER}).json()
        for part, name in (
            (trip, "Plan"),
            (trip["summary"], "Summary"),
            (trip["fuel_stops"][0], "FuelStop"),
            (trip["fuel_stops"][0]["station"], "Station"),
            (trip["vehicle"], "Vehicle"),
            (trip["meta"], "Meta"),
        ):
            assert set(part) == set(schemas[name]["properties"]), name

    def test_geometry_is_geojson(self, client: Client) -> None:
        line = post(client, {"start": CHICAGO, "finish": DENVER}).json()["geometry"]
        assert line["type"] == "LineString"
        assert line["coordinates"][0] == pytest.approx([-87.0, 40.0])  # longitude first
        assert line["coordinates"][-1] == pytest.approx([LINE[-1][1], LINE[-1][0]])

    def test_one_call_then_none(self, client: Client, road: Outside) -> None:
        body = {"start": CHICAGO, "finish": DENVER}
        assert [post(client, body).json()["meta"]["routing_calls"] for _ in range(3)] == [1, 0, 0]
        # Other fuel, same road.
        assert post(client, body | {"starting_fuel_gallons": 40}).json()["meta"]["routing_calls"] == 0
        assert len(road.requests) == 1

    def test_street_address_is_one_more_call(self, client: Client, road: Outside) -> None:
        road.answer_json(CENSUS, match())
        meta = post(client, {"start": WACKER, "finish": DENVER}).json()["meta"]
        assert (meta["routing_calls"], meta["address_calls"]) == (1, 1)

    def test_starting_fuel(self, client: Client) -> None:
        trip = post(client, {"start": CHICAGO, "finish": DENVER, "starting_fuel_gallons": 31}).json()
        assert trip["fuel_stops"][0]["station"]["id"] == 1
        assert trip["vehicle"]["starting_fuel_gallons"] == 31
        response = post(client, {"start": CHICAGO, "finish": DENVER, "starting_fuel_gallons": 0})
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "no_station_in_range"
        assert response.json()["error"]["details"]["to_mile"] == pytest.approx(300, abs=1)

    def test_map_link_keeps_the_places_away_from_servers(self, client: Client) -> None:
        body = {"start": CHICAGO, "finish": DENVER, "starting_fuel_gallons": 45}
        link = post(client, body).json()["map_url"]
        page, places = link.split("#")
        assert page == "http://testserver/"
        assert places == "start=Chicago%2C+IL&finish=Denver%2C+CO&starting_fuel_gallons=45.0"

    def test_without_the_final_slash(self, client: Client) -> None:
        assert post(client, {"start": CHICAGO, "finish": DENVER}, "/api/v1/routes").status_code == 200

    def test_works_without_a_cache(self, client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken(*args: object) -> None:
            raise ConnectionError

        monkeypatch.setattr(cache, "get", broken)
        monkeypatch.setattr(cache, "set", broken)
        assert post(client, {"start": CHICAGO, "finish": DENVER}).status_code == 200

    def test_no_places_in_the_log(self, client: Client, road: Outside, caplog: pytest.LogCaptureFixture) -> None:
        road.answer_json(CENSUS, match())
        caplog.set_level(logging.INFO)
        post(client, {"start": WACKER, "finish": DENVER})
        assert "Planned 1000 miles, 2 stops, 2 outside calls" in caplog.text
        assert "acker" not in caplog.text.lower()
        assert "Denver" not in caplog.text


class TestRefused:
    """None of these may reach the database or an outside service: there is no django_db mark and no answer ready."""

    @pytest.mark.parametrize(
        ("body", "field"),
        [
            ({}, "start"),
            ({"start": CHICAGO}, "finish"),
            ({"start": "", "finish": DENVER}, "start"),
            ({"start": None, "finish": DENVER}, "start"),
            ({"start": ["a"], "finish": DENVER}, "start"),
            ({"start": "x" * 201, "finish": DENVER}, "start"),
            ({"start": "Chicago\0, IL", "finish": DENVER}, "start"),
            ({"start": CHICAGO, "finish": DENVER, "starting_fuel_gallons": -1}, "starting_fuel_gallons"),
            ({"start": CHICAGO, "finish": DENVER, "starting_fuel_gallons": 50.1}, "starting_fuel_gallons"),
            ({"start": CHICAGO, "finish": DENVER, "starting_fuel_gallons": "full"}, "starting_fuel_gallons"),
            ({"start": CHICAGO, "finish": DENVER, "starting_fuel": 10}, "starting_fuel"),
            ([], "non_field_errors"),
        ],
    )
    def test_invalid_input(self, client: Client, body: Any, field: str) -> None:
        response = post(client, body)
        assert response.status_code == 400
        error = response.json()["error"]
        assert error["code"] == "invalid_input"
        assert field in error["details"]

    @pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "1e999"])
    def test_strange_numbers(self, client: Client, value: str) -> None:
        body = f'{{"start": "{CHICAGO}", "finish": "{DENVER}", "starting_fuel_gallons": {value}}}'
        assert post(client, body).status_code == 400

    @pytest.mark.parametrize("body", ["", "{", "start=Chicago", "\xff"])
    def test_not_json(self, client: Client, body: str) -> None:
        response = post(client, body)
        assert response.status_code == 400
        assert response.json()["error"]["code"] in {"malformed_request", "invalid_input"}

    @pytest.mark.parametrize(
        ("start", "finish", "code", "field"),
        [
            ("Chicago", DENVER, "state_required", "start"),
            (CHICAGO, "Dnver, CO", "unknown_place", "finish"),
            (CHICAGO, "Toronto, ON", "outside_usa", "finish"),
            ("49.2827, -123.1207", DENVER, "outside_usa", "start"),
        ],
    )
    def test_place_problems_name_the_field(
        self, client: Client, start: str, finish: str, code: str, field: str
    ) -> None:
        response = post(client, {"start": start, "finish": finish})
        assert response.status_code == 400
        error = response.json()["error"]
        assert (error["code"], error["details"]["field"]) == (code, field)
        assert error["request_id"] == response["X-Request-ID"]

    def test_same_place(self, client: Client) -> None:
        response = post(client, {"start": CHICAGO, "finish": "chicago il"})
        assert response.json()["error"]["code"] == "same_place"

    def test_other_methods_and_formats(self, client: Client) -> None:
        response = client.get(URL)
        assert (response.status_code, response.json()["error"]["code"]) == (405, "method_not_allowed")
        response = client.post(URL, {"start": CHICAGO})
        assert (response.status_code, response.json()["error"]["code"]) == (415, "unsupported_media_type")


class TestTrouble:
    @pytest.mark.django_db
    def test_no_stations_costs_no_call(self, client: Client, outside: Outside) -> None:
        response = post(client, {"start": CHICAGO, "finish": DENVER})
        assert (response.status_code, response.json()["error"]["code"]) == (503, "no_stations")
        assert outside.requests == []

    def test_dead_database_costs_no_call(
        self, client: Client, outside: Outside, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken() -> None:
            raise OperationalError("could not connect to db.internal")

        monkeypatch.setattr(views, "get_index", broken)
        response = post(client, {"start": CHICAGO, "finish": DENVER})
        assert (response.status_code, response.json()["error"]["code"]) == (503, "unavailable")
        assert b"db.internal" not in response.content
        assert outside.requests == []

    @pytest.mark.usefixtures("stations")
    def test_routing_service_down(self, client: Client, outside: Outside, caplog: pytest.LogCaptureFixture) -> None:
        outside.answer(OSRM, lambda request: httpx.Response(500))
        response = post(client, {"start": CHICAGO, "finish": DENVER})
        assert (response.status_code, response.json()["error"]["code"]) == (503, "routing_unavailable")
        assert response["Retry-After"] == "20"
        assert [record.levelname for record in caplog.records if record.name == "django.request"] == []


class TestPostmanCollection:
    """The collection people try first must not drift away from the API."""

    @staticmethod
    def requests() -> list[tuple[str, dict[str, Any]]]:
        path: Path = settings.BASE_DIR / "postman" / "fuelroute.postman_collection.json"
        folders = json.loads(path.read_text(encoding="utf-8"))["item"]
        return [(folder["name"], item) for folder in folders for item in folder["item"]]

    def test_addresses_exist(self) -> None:
        for _, item in self.requests():
            address = item["request"]["url"]["raw"]
            assert address.startswith("{{base_url}}/")
            resolve_url(address.removeprefix("{{base_url}}"))

    def test_trips_are_valid(self, outside: Outside) -> None:
        outside.answer_json(CENSUS, match())
        trips = [json.loads(item["request"]["body"]["raw"]) for name, item in self.requests() if name == "Trips"]
        assert len(trips) == 7
        for trip in trips:
            assert TripSerializer(data=trip).is_valid()
            resolve(trip["start"])
            resolve(trip["finish"])

    def test_mistakes_give_the_code_they_expect(self) -> None:
        checked = 0
        for name, item in self.requests():
            if name != "Mistakes" or item["name"] in {"No road", "No station in range", "Missing field"}:
                continue
            with pytest.raises(Problem) as caught:
                resolve(json.loads(item["request"]["body"]["raw"])["start"])
            assert f'"{caught.value.code}"' in "".join(item["event"][0]["script"]["exec"])
            checked += 1
        assert checked == 3

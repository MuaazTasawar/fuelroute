"""What people type, and where it leads."""

import logging
from typing import Any

import httpx
import pytest
from django.core.cache import cache

from apps.common.errors import Problem, exception_handler
from apps.places import census
from apps.places.gazetteer import resolve
from apps.places.outline import in_usa
from tests.conftest import Outside

CENSUS = "geocoding.geo.census.gov"
WACKER = "233 S Wacker Dr, Chicago, IL 60606"


def match(state: str = "IL", label: str = "233 S WACKER DR, CHICAGO, IL, 60606") -> dict[str, Any]:
    found = {
        "matchedAddress": label,
        "addressComponents": {"state": state},
        "coordinates": {"x": -87.6366, "y": 41.8789},
    }
    return {"result": {"addressMatches": [found]}}


def problem(text: str) -> Problem:
    with pytest.raises(Problem) as caught:
        resolve(text)
    return caught.value


class TestTowns:
    @pytest.mark.parametrize(
        ("text", "label"),
        [
            ("Chicago, IL", "Chicago, IL"),
            ("  chicago   il ", "Chicago, IL"),
            ("CHICAGO,IL", "Chicago, IL"),
            ("Chicago, Illinois", "Chicago, IL"),
            ("Chicago, IL, USA", "Chicago, IL"),
            ("Chicago, IL 60601, United States", "Chicago, IL"),
            ("St Louis, Missouri", "St. Louis, MO"),
            ("Saint Louis MO", "St. Louis, MO"),
            ("Winston Salem, NC", "Winston-Salem, NC"),
            ("Coeur d\u2019Alene, ID", "Coeur d'Alene, ID"),
            ("Washington DC", "Washington, DC"),
            ("Washington, District of Columbia", "Washington, DC"),
            ("Charleston, West Virginia", "Charleston, WV"),
            ("New York, New York", "New York, NY"),
            ("New York City, NY", "New York City, NY"),
            ("Brooklyn, New York, NY", "Brooklyn, NY"),
            ("Kansas City, Kansas", "Kansas City, KS"),
            ("Kansas City, Missouri", "Kansas City, MO"),
            ("Nashville, TN", "Nashville, TN"),
            ("Louisville, KY", "Louisville, KY"),
            ("Breezewood, PA", "Breezewood, PA"),
            ("Lakeview, AL", "Lakeview, AL"),
            ("Lake View, AL", "Lake View, AL"),
        ],
    )
    def test_ways_to_write_a_town(self, text: str, label: str, outside: Outside) -> None:
        place = resolve(text)
        assert place.label == label
        assert place.outside_calls == 0
        assert outside.requests == []
        assert in_usa(place.latitude, place.longitude)

    def test_position(self) -> None:
        place = resolve("Dallas, TX")
        assert (place.latitude, place.longitude) == pytest.approx((32.78, -96.80), abs=0.1)


class TestProblems:
    @pytest.mark.parametrize(
        ("text", "code", "words"),
        [
            ("", "invalid_place", "1 to 200 characters"),
            ("x" * 201, "invalid_place", "1 to 200 characters"),
            ("Chicago", "state_required", '"Chicago, IL"'),
            ("New York", "state_required", 'Did you mean "New York, NY"?'),
            ("Texas", "unknown_place", "whole state"),
            ("TX", "unknown_place", "was not found"),
            ("Paris, France", "unknown_place", 'Use "City, ST"'),
            ("60601", "unknown_place", 'Use "City, ST"'),
            ("Zzyzzx Qqqq, CA", "unknown_place", 'Use "City, ST"'),
            ("Toronto, ON", "outside_usa", "not in the USA"),
            ("<script>alert(1)</script>", "unknown_place", "was not found"),
            ("'; DROP TABLE x; --, TX", "unknown_place", "was not found"),
        ],
    )
    def test_code_and_message(self, text: str, code: str, words: str) -> None:
        found = problem(text)
        assert (found.status_code, found.code) == (400, code)
        assert words in found.message

    def test_typing_error_gets_a_suggestion(self) -> None:
        found = problem("Chcago, IL")
        assert "Did you mean Chicago, IL?" in found.message
        assert found.details["suggestions"][0] == "Chicago, IL"

    def test_two_towns_of_one_name(self) -> None:
        found = problem("Red Rock, AZ")
        assert found.code == "ambiguous_place"
        assert len(found.details["options"]) == 2
        for option in found.details["options"]:
            resolve(f"{option['latitude']}, {option['longitude']}")

    def test_becomes_the_api_error_format(self) -> None:
        response = exception_handler(problem("Chicago"), {})
        assert response.status_code == 400
        assert response.data["error"]["code"] == "state_required"
        assert "IL" in response.data["error"]["details"]["states"]


class TestCoordinates:
    @pytest.mark.parametrize("text", ["41.88113,-87.62981", " 41.88113 , -87.62981 ", "+41.88113 -87.62981"])
    def test_formats(self, text: str) -> None:
        place = resolve(text)
        assert (place.latitude, place.longitude, place.label) == (41.88113, -87.62981, "41.88113, -87.62981")

    @pytest.mark.parametrize(
        ("where", "latitude", "longitude", "inside"),
        [
            ("Detroit", 42.3314, -83.0458, True),
            ("Windsor, across the river", 42.3149, -83.0364, False),
            ("El Paso", 31.7619, -106.4850, True),
            ("Ciudad Juarez", 31.6904, -106.4245, False),
            ("San Diego", 32.7157, -117.1611, True),
            ("Tijuana", 32.5149, -117.0382, False),
            ("Key West", 24.5551, -81.7800, True),
            ("Honolulu", 21.3069, -157.8583, True),
            ("Anchorage", 61.2181, -149.9003, True),
            ("Aleutians beyond 180 degrees", 52.90, 173.10, True),
            ("Manhattan", 40.7831, -73.9712, True),
            ("Toronto", 43.65, -79.38, False),
            ("San Juan, Puerto Rico", 18.4655, -66.1057, False),
            ("Lake Superior", 47.8, -87.5, False),
            ("Atlantic", 35.0, -60.0, False),
            ("Zero", 0.0, 0.0, False),
        ],
    )
    def test_border(self, where: str, latitude: float, longitude: float, inside: bool) -> None:
        assert in_usa(latitude, longitude) is inside, where

    def test_swapped_order_is_explained(self) -> None:
        found = problem("-87.62981, 41.88113")
        assert found.code == "outside_usa"
        assert "did you swap" in found.message

    def test_impossible_values(self) -> None:
        assert problem("999, -87").code == "outside_usa"


class TestStreetAddress:
    def test_one_call_then_remembered(self, outside: Outside) -> None:
        outside.answer_json(CENSUS, match())
        place = resolve(WACKER)
        assert (place.label, place.outside_calls) == ("233 S WACKER DR, CHICAGO, IL, 60606", 1)
        assert (place.latitude, place.longitude) == (41.8789, -87.6366)
        again = resolve(WACKER.upper())
        assert (again.latitude, again.outside_calls) == (41.8789, 0)
        assert len(outside.requests) == 1
        assert outside.requests[0].url.params["address"] == WACKER

    def test_unknown_address_is_remembered_too(self, outside: Outside) -> None:
        outside.answer_json(CENSUS, {"result": {"addressMatches": []}})
        assert problem("1 Nowhere Blvd, Chicago, IL").code == "unknown_place"
        assert problem("1 Nowhere Blvd, Chicago, IL").code == "unknown_place"
        assert len(outside.requests) == 1

    def test_territory(self, outside: Outside) -> None:
        outside.answer_json(CENSUS, match(state="PR"))
        assert problem("1 Calle Sol, San Juan, TX").code == "outside_usa"

    @pytest.mark.parametrize(
        "answer",
        [
            httpx.Response(500),
            httpx.Response(302, headers={"Location": "http://localhost/"}),
            httpx.Response(200, text="<html>maintenance</html>"),
            httpx.Response(200, json={"result": None}),
            httpx.Response(200, json={"result": {"addressMatches": [{"matchedAddress": "x"}]}}),
            httpx.ReadTimeout("slow"),
            httpx.ConnectError("refused"),
        ],
    )
    def test_service_trouble(
        self, outside: Outside, answer: httpx.Response | Exception, caplog: pytest.LogCaptureFixture
    ) -> None:
        def respond(request: httpx.Request) -> httpx.Response:
            if isinstance(answer, Exception):
                raise answer
            return answer

        outside.answer(CENSUS, respond)
        found = problem(WACKER)
        assert (found.status_code, found.code) == (503, "address_service_unavailable")
        assert "Wacker" not in caplog.text
        outside.answer_json(CENSUS, match())  # the failure was not remembered
        assert resolve(WACKER).outside_calls == 1

    def test_works_without_a_cache(self, outside: Outside, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken(*args: object) -> None:
            raise ConnectionError

        monkeypatch.setattr(cache, "get", broken)
        monkeypatch.setattr(cache, "set", broken)
        outside.answer_json(CENSUS, match())
        assert resolve(WACKER).outside_calls == 1

    def test_addresses_stay_out_of_logs_and_cache_keys(
        self, outside: Outside, caplog: pytest.LogCaptureFixture
    ) -> None:
        outside.answer_json(CENSUS, match())
        caplog.set_level(logging.INFO)
        resolve(WACKER)
        assert "Wacker" not in caplog.text
        assert "acker" not in census._cache_key(WACKER)

"""Speed and protection: what is remembered, who is refused, and what happens without a cache."""

import json
import threading
import time
from typing import Any

import httpx
import numpy as np
import pytest
from django.conf import settings
from django.core.cache import cache
from django.db import OperationalError
from django.test import Client
from hypothesis import given
from hypothesis import settings as hypothesis_settings
from hypothesis import strategies as st

from apps.api import views
from apps.common import limits, store
from apps.common.errors import Problem
from apps.places.gazetteer import resolve
from apps.planner.simplify import TOLERANCE_MILES, simplify
from apps.routing.service import get_route
from apps.stations import index
from apps.stations.models import ImportRun, Station
from config import warm_up
from tests.conftest import Outside
from tests.test_api import CHICAGO, DENVER, post, road, stations  # noqa: F401  (fixtures)
from tests.test_places import CENSUS, match
from tests.test_routing import OSRM, osrm_answer

ANY_JSON = st.recursive(
    st.none() | st.booleans() | st.floats() | st.text(max_size=5),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=8), inner, max_size=3),
)
TRIP = {"start": CHICAGO, "finish": DENVER}


@pytest.mark.usefixtures("stations", "road")
class TestRememberedPlans:
    def test_same_answer_without_planning_again(self, client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        first = post(client, TRIP).json()

        def not_again(*args: object) -> None:
            raise AssertionError("planned again")

        monkeypatch.setattr(views, "make_plan", not_again)
        second = post(client, TRIP).json()
        assert (first["meta"].pop("routing_calls"), second["meta"].pop("routing_calls")) == (1, 0)
        first["meta"].pop("took_ms")
        second["meta"].pop("took_ms")
        assert first == second

    def test_labels_are_not_remembered_for_others(self, client: Client) -> None:
        post(client, TRIP)
        place = resolve(CHICAGO)
        text = f"{place.latitude}, {place.longitude}"
        trip = post(client, TRIP | {"start": text}).json()
        assert trip["meta"]["routing_calls"] == 0
        assert trip["start"]["label"] == text

    def test_refusals_are_remembered_too(self, client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        body = TRIP | {"starting_fuel_gallons": 1}
        first = post(client, body).json()["error"]
        monkeypatch.setattr(views, "make_plan", None)
        response = post(client, body)
        second = response.json()["error"]
        assert (response.status_code, second["code"]) == (400, "no_station_in_range")
        assert (first["message"], first["details"]) == (second["message"], second["details"])

    def test_new_prices_count_at_once(self, client: Client) -> None:
        before = post(client, TRIP).json()["summary"]["total_fuel_cost"]
        Station.objects.update(price=6)
        ImportRun.objects.create(created=0, updated=3, removed=0, total=3)
        index.reset()  # what a minute does
        after = post(client, TRIP).json()
        assert after["summary"]["total_fuel_cost"] > before
        assert after["meta"]["routing_calls"] == 0  # the road is still the same

    def test_every_input_that_matters_is_in_the_key(self, client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        costs = [post(client, TRIP).json()["summary"]["gallons_used"]]
        costs.append(post(client, TRIP | {"starting_fuel_gallons": 40}).json()["summary"]["gallons_bought"])
        monkeypatch.setattr(settings, "VEHICLE_MILES_PER_GALLON", 8.0)
        costs.append(post(client, TRIP).json()["summary"]["gallons_used"])
        assert costs == [100, 60, 125]


class TestClientLimit:
    @pytest.fixture(autouse=True)
    def _three_a_minute(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "CLIENT_REQUESTS_PER_MINUTE", 3)
        monkeypatch.setattr(limits.time, "time", lambda: 1_000_000_010.0)

    def test_refused_with_the_time_to_wait(self, client: Client) -> None:
        codes = [post(client, {}).status_code for _ in range(5)]
        assert codes == [400, 400, 400, 429, 429]
        response = post(client, {})
        assert response.json()["error"]["code"] == "rate_limited"
        assert 1 <= int(response["Retry-After"]) <= 61

    def test_next_minute_starts_again(self, client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        for _ in range(4):
            post(client, {})
        monkeypatch.setattr(limits.time, "time", lambda: 1_000_000_070.0)
        assert post(client, {}).status_code == 400

    def test_header_cannot_be_used_to_look_like_someone_else(self, client: Client) -> None:
        def send(address: str) -> int:
            return client.post(
                "/api/v1/routes/", "{}", "application/json", headers={"X-Forwarded-For": address}
            ).status_code

        assert [send(f"10.0.0.{n}") for n in range(4)] == [400, 400, 400, 429]

    def test_other_pages_are_not_limited(self, client: Client) -> None:
        for _ in range(4):
            post(client, {})
        assert client.get("/api/v1/health/live/").status_code == 200

    def test_dead_cache_limits_nobody(self, client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken(*args: object) -> None:
            raise ConnectionError

        monkeypatch.setattr(cache, "add", broken)
        assert {post(client, {}).status_code for _ in range(6)} == {400}

    @pytest.mark.parametrize(
        ("address", "client_id"),
        [
            ("203.0.113.9", "203.0.113.9"),
            (" 203.0.113.9 ", "203.0.113.9"),
            ("::ffff:203.0.113.9", "203.0.113.9"),
            ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::"),
            ("2001:db8:1:2:bbbb::9", "2001:db8:1:2::"),
            ("2001:db8:1:3::1", "2001:db8:1:3::"),
            ("nonsense\r\nSET x", "unknown"),
            (None, "unknown"),
        ],
    )
    def test_who_counts_as_one_client(self, address: str | None, client_id: str) -> None:
        assert limits.client_of(address) == client_id


class TestHostileInput:
    @pytest.mark.parametrize("body", ["[" * 9000, '{"start":' + "[" * 8000, '{"a":' * 3000])
    def test_deep_nesting(self, client: Client, body: str) -> None:
        response = post(client, body)
        assert (response.status_code, response.json()["error"]["code"]) == (400, "malformed_request")

    @pytest.mark.parametrize("size", [17_000, 5_000_000])
    def test_large_body(self, client: Client, size: int) -> None:
        response = post(client, {"start": "x" * size, "finish": DENVER})
        assert (response.status_code, response.json()["error"]["code"]) == (413, "request_too_large")
        assert len(response.content) < 300

    @hypothesis_settings(max_examples=400, deadline=None, database=None)
    @given(
        st.one_of(
            st.text(max_size=60),
            st.text(max_size=20).map(lambda text: f"{text}, TX"),
            st.text("0123456789.,-+ ", max_size=25),
            st.from_regex(r"[A-Z][a-z]{1,9}( [A-Z][a-z]{1,9})?, [A-Z]{2}", fullmatch=True),
        )
    )
    def test_any_text_gets_a_proper_answer(self, text: str) -> None:
        fake = Outside()
        fake.answer_json(CENSUS, {"result": {"addressMatches": []}})
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("apps.common.http.client._transport", httpx.MockTransport(fake.handle))
            # Finish and start are the same, so a valid place ends in "same_place", before any database query.
            response = post(Client(), {"start": text, "finish": text})
        assert response.status_code == 400, text
        assert response.json()["error"]["message"]

    @hypothesis_settings(max_examples=200, deadline=None, database=None)
    @given(ANY_JSON)
    def test_any_json_gets_a_proper_answer(self, body: Any) -> None:
        assert post(Client(), body if not isinstance(body, str) else json.dumps(body)).status_code == 400


class TestWaitingOutside:
    def test_slow_services_cannot_take_every_thread(self, outside: Outside) -> None:
        release = threading.Event()

        def slow(request: httpx.Request) -> httpx.Response:
            release.wait(10)
            return httpx.Response(200, json=osrm_answer())

        outside.answer(OSRM, slow)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(settings, "ROUTING_OSRM_INTERVAL", 0.0)
            threads = [
                threading.Thread(target=get_route, args=((40.0, -90.0 - n), (41.0, -80.0)))
                for n in range(limits.MAX_WAITING_OUTSIDE)
            ]
            for thread in threads:
                thread.start()
            # Two routes may share a lock and wait for each other; that takes up a place as well.
            deadline = time.monotonic() + 10
            while limits._outside._value and time.monotonic() < deadline:
                time.sleep(0.01)
            with pytest.raises(Problem) as caught:
                get_route((30.0, -90.0), (41.0, -80.0))
            release.set()
            for thread in threads:
                thread.join(10)
            assert (caught.value.status_code, caught.value.code) == (503, "busy")
            assert get_route((30.0, -90.0), (41.0, -80.0)).calls == 1  # room again

    def test_a_failure_gives_the_place_back(self) -> None:
        for _ in range(limits.MAX_WAITING_OUTSIDE + 1):
            with pytest.raises(KeyError), limits.outside_call():
                raise KeyError

    def test_street_addresses_count_too(self, outside: Outside) -> None:
        def look(request: httpx.Request) -> httpx.Response:
            assert limits._outside._value == limits.MAX_WAITING_OUTSIDE - 1
            return httpx.Response(200, json=match())

        outside.answer(CENSUS, look)
        resolve("233 S Wacker Dr, Chicago, IL")


class TestStore:
    def test_dead_cache_is_tried_once_then_left_alone(self, monkeypatch: pytest.MonkeyPatch) -> None:
        tries: list[str] = []
        clock = [100.0]
        monkeypatch.setattr(store.time, "monotonic", lambda: clock[0])

        def broken(key: str, *args: object) -> None:
            tries.append(key)
            raise ConnectionError

        for name in ("get", "set", "add"):
            monkeypatch.setattr(cache, name, broken)
        assert store.get("a") is None
        store.put("b", 1, 60)
        assert store.count("c", 60) == 0
        assert tries == ["a"]
        clock[0] += store.PAUSE_SECONDS + 0.1
        store.put("d", 1, 60)
        assert tries == ["a", "d"]
        monkeypatch.undo()
        store.reset()
        store.put("e", 5, 60)
        assert store.get("e") == 5

    def test_counting(self) -> None:
        assert [store.count("n", 60) for _ in range(3)] == [1, 2, 3]
        assert store.count("other", 60) == 1

    def test_value_that_expires_while_counting(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def gone(key: str) -> int:
            raise ValueError

        monkeypatch.setattr(cache, "incr", gone)
        assert store.count("n", 60) == 1


class TestWarmUp:
    @pytest.mark.usefixtures("stations")
    def test_loads_the_stations(self) -> None:
        warm_up.warm_up()
        assert index._index is not None
        assert len(index._index) == 3

    @pytest.mark.django_db
    def test_empty_database(self) -> None:
        warm_up.warm_up()

    def test_database_down_does_not_stop_the_start(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        def broken() -> None:
            raise OperationalError("could not connect to db.internal")

        monkeypatch.setattr(warm_up, "get_index", broken)
        monkeypatch.setattr(warm_up.connection, "close", lambda: None)
        warm_up.warm_up()
        assert "first request instead" in caplog.text
        assert "db.internal" not in caplog.text


def test_simplify_gives_the_same_line_as_the_textbook_method() -> None:
    def textbook(points: np.ndarray, x: np.ndarray, y: np.ndarray, first: int, last: int) -> set[int]:
        dx, dy = x[last] - x[first], y[last] - y[first]
        px, py = x[first : last + 1] - x[first], y[first : last + 1] - y[first]
        share = np.clip((px * dx + py * dy) / ((dx * dx + dy * dy) or 1.0), 0, 1)
        away = np.hypot(px - share * dx, py - share * dy)
        worst = int(away.argmax())
        if away[worst] <= TOLERANCE_MILES:
            return {first, last}
        middle = first + worst
        return textbook(points, x, y, first, middle) | textbook(points, x, y, middle, last)

    rng = np.random.default_rng(3)
    for _ in range(10):
        points = np.array([40.0, -90.0]) + np.cumsum(rng.normal(0, 0.002, (1500, 2)), axis=0)
        y = points[:, 0] * np.radians(1.0) * 3958.8
        x = points[:, 1] * np.radians(1.0) * 3958.8 * np.cos(np.radians(points[:, 0].mean()))
        expected = points[sorted(textbook(points, x, y, 0, len(points) - 1))]
        assert simplify(points).tolist() == expected.tolist()

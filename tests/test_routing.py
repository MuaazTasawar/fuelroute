"""Routes when everything works: decoding, caching, call counting and pacing."""

import math
import os
import random
import threading
import time
from typing import Any

import httpx
import numpy as np
import pytest
import redis
from django.conf import settings
from django.core.cache import cache

from apps.common.errors import Problem
from apps.routing import limiter
from apps.routing.base import ProviderFailed, decode_polyline, make_route
from apps.routing.service import RouteResult, get_route
from tests.conftest import Outside

OSRM = "router.project-osrm.org"
ORS = "api.heigit.org"
CHICAGO, DALLAS = (41.837, -87.6849), (32.7933, -96.7665)


def encode(points: list[tuple[float, float]]) -> str:
    """The textbook encoder, written separately from the decoder it checks."""
    text, last = "", (0, 0)
    for point in points:
        now = (round(point[0] * 1e5), round(point[1] * 1e5))
        for old, new in zip(last, now, strict=True):
            value = (new - old) << 1
            value = ~value if new < old else value
            while value >= 32:
                text += chr((32 | (value & 31)) + 63)
                value >>= 5
            text += chr(value + 63)
        last = now
    return text


LINE = encode([CHICAGO, (38.0, -91.0), DALLAS])


def osrm_answer(meters: float = 1609344.0, geometry: str = LINE, off_road: float = 20.0) -> dict[str, Any]:
    return {
        "code": "Ok",
        "routes": [{"distance": meters, "duration": 36000.0, "geometry": geometry}],
        "waypoints": [{"distance": off_road}, {"distance": 5.0}],
    }


@pytest.fixture(autouse=True)
def _no_pacing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ROUTING_OSRM_INTERVAL", 0.0)


class TestPolyline:
    def test_example_from_the_format_description(self) -> None:
        points = decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@")
        assert points.tolist() == [[38.5, -120.2], [40.7, -120.95], [43.252, -126.453]]

    def test_random_routes_survive_a_round_trip(self) -> None:
        rng = random.Random(7)
        for _ in range(200):
            points = [(rng.uniform(-90, 90), rng.uniform(-180, 180)) for _ in range(rng.randint(1, 60))]
            decoded = decode_polyline(encode(points))
            np.testing.assert_allclose(decoded, points, atol=0.6e-5)

    def test_coast_to_coast_is_fast(self) -> None:
        text = encode([(40 + math.sin(n / 500), -74 - n * 0.001) for n in range(40_000)])
        decode_polyline(text)
        started = time.thread_time()  # working time only, so other programs do not count
        assert len(decode_polyline(text)) == 40_000
        assert time.thread_time() - started < 0.25

    def test_empty(self) -> None:
        assert decode_polyline("").shape == (0, 2)

    @pytest.mark.parametrize("bad", ["_p~iF", "_p~iF~ps|", "\x01\x01", "_" * 20 + "??", "é?"])
    def test_garbage(self, bad: str) -> None:
        with pytest.raises(ValueError):  # noqa: PT011
            decode_polyline(bad)

    @pytest.mark.parametrize(
        ("meters", "polyline"),
        [(-1, LINE), (math.nan, LINE), (None, LINE), (1, ""), (1, None), (1, encode([(95.0, 0.0), (96.0, 0.0)]))],
    )
    def test_unusable_routes_are_refused(self, meters: Any, polyline: Any) -> None:
        with pytest.raises(ProviderFailed):
            make_route(meters, 1, polyline, "x")


class TestCalls:
    def test_new_route_is_one_call_and_a_known_one_none(self, outside: Outside) -> None:
        outside.answer_json(OSRM, osrm_answer())
        first = get_route(CHICAGO, DALLAS)
        second = get_route(CHICAGO, DALLAS)
        assert (first.calls, second.calls, len(outside.requests)) == (1, 0, 1)
        assert first.route == second.route
        assert first.route.distance_miles == pytest.approx(1000)
        assert first.route.points[0].tolist() == pytest.approx(CHICAGO)

    def test_request_is_what_osrm_expects(self, outside: Outside) -> None:
        outside.answer_json(OSRM, osrm_answer())
        get_route(CHICAGO, DALLAS)
        request = outside.requests[0]
        assert request.url.path == "/route/v1/driving/-87.68490,41.83700;-96.76650,32.79330"
        assert request.url.params["overview"] == "full"
        assert request.headers["User-Agent"] == "fuelroute/1.0"

    def test_direction_matters(self, outside: Outside) -> None:
        outside.answer_json(OSRM, osrm_answer())
        get_route(CHICAGO, DALLAS)
        assert get_route(DALLAS, CHICAGO).calls == 1

    def test_identical_requests_together_share_one_call(self, outside: Outside) -> None:
        def slow(request: httpx.Request) -> httpx.Response:
            time.sleep(0.2)
            return httpx.Response(200, json=osrm_answer())

        outside.answer(OSRM, slow)
        results: list[RouteResult] = []

        def request() -> None:
            results.append(get_route(CHICAGO, DALLAS))
            # Django gives every thread its own Redis connections. These threads end here, so close them.
            for pool in getattr(getattr(cache, "_cache", None), "_pools", {}).values():
                pool.disconnect()

        threads = [threading.Thread(target=request) for _ in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        assert len(outside.requests) == 1
        assert sorted(result.calls for result in results) == [0] * 11 + [1]

    @pytest.mark.parametrize("code", ["NoRoute", "NoSegment"])
    def test_no_route_is_an_answer_and_is_remembered(self, outside: Outside, code: str) -> None:
        outside.answer_json(OSRM, {"code": code, "message": "x"}, status=400)
        for _ in range(2):
            with pytest.raises(Problem) as caught:
                get_route(CHICAGO, DALLAS)
            assert (caught.value.status_code, caught.value.code) == (400, "no_route")
        assert len(outside.requests) == 1

    def test_point_far_from_any_road(self, outside: Outside) -> None:
        outside.answer_json(OSRM, osrm_answer(off_road=50_000))
        with pytest.raises(Problem) as caught:
            get_route(CHICAGO, DALLAS)
        assert caught.value.code == "no_route"


class TestPacing:
    @staticmethod
    def book(times: int, interval: float) -> list[float]:
        """When each of several simultaneous callers got its turn, in seconds from the start."""
        started = time.monotonic()
        turns: list[float] = []

        def caller() -> None:
            limiter.wait_for_turn("test", interval, 5.0)
            turns.append(time.monotonic() - started)

        threads = [threading.Thread(target=caller) for _ in range(times)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        return sorted(turns)

    @staticmethod
    def assert_spaced(turns: list[float], interval: float) -> None:
        """Nobody goes before their turn. A busy computer can only make a caller late, never early."""
        assert len(turns) == 5
        assert all(turn > n * interval - 0.02 for n, turn in enumerate(turns)), turns

    def test_calls_are_spaced_out(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(limiter, "_book", None)
        turns = self.book(5, 0.2)
        self.assert_spaced(turns, 0.2)

    @pytest.mark.skipif(not os.environ.get("REDIS_URL"), reason="needs Redis")
    def test_calls_are_spaced_out_through_redis(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def not_locally(*args: object) -> float:
            raise AssertionError("fell back to the local limit")

        monkeypatch.setattr(limiter, "_book_locally", not_locally)
        turns = self.book(5, 0.2)
        self.assert_spaced(turns, 0.2)
        limiter.wait_for_turn("crowded", 10.0, 1.0)
        with pytest.raises(limiter.TooBusy):
            limiter.wait_for_turn("crowded", 10.0, 1.0)

    def test_gives_up_when_the_queue_is_long(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(limiter, "_book", None)
        limiter.wait_for_turn("test", 10.0, 1.0)
        with pytest.raises(limiter.TooBusy):
            limiter.wait_for_turn("test", 10.0, 1.0)

    def test_no_interval_means_no_waiting(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def no_sleep(seconds: float) -> None:
            raise AssertionError("waited")

        monkeypatch.setattr(limiter.time, "sleep", no_sleep)
        for _ in range(100):
            limiter.wait_for_turn("test", 0, 0)

    def test_without_redis_the_local_limit_takes_over(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken(**kwargs: object) -> int:
            raise redis.ConnectionError

        monkeypatch.setattr(limiter, "_book", broken)
        limiter.wait_for_turn("test", 10.0, 1.0)
        with pytest.raises(limiter.TooBusy):
            limiter.wait_for_turn("test", 10.0, 1.0)

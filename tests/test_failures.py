"""Routing when things break. The API must answer quickly and clearly, whatever an outside service does."""

import socket
import threading
import time
from collections.abc import Iterator

import httpx
import pytest
from django.conf import settings
from django.core.cache import cache

from apps.common import http
from apps.common.errors import Problem, exception_handler
from apps.routing import limiter, service
from apps.routing.service import get_route
from tests.conftest import Outside
from tests.test_routing import CHICAGO, DALLAS, LINE, ORS, OSRM, osrm_answer

ORS_ANSWER = {"routes": [{"summary": {"distance": 1609344.0, "duration": 36000.0}, "geometry": LINE}]}


@pytest.fixture(autouse=True)
def _no_pacing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ROUTING_OSRM_INTERVAL", 0.0)


@pytest.fixture
def second_service(monkeypatch: pytest.MonkeyPatch, outside: Outside) -> None:
    monkeypatch.setattr(settings, "ORS_API_KEY", "test-key")
    monkeypatch.setattr(limiter, "wait_for_turn", lambda *args: None)
    outside.answer_json(ORS, ORS_ANSWER)


def problem() -> Problem:
    with pytest.raises(Problem) as caught:
        get_route(CHICAGO, DALLAS)
    return caught.value


BROKEN = [
    pytest.param(httpx.ConnectTimeout("slow"), id="connect timeout"),
    pytest.param(httpx.ReadTimeout("slow"), id="read timeout"),
    pytest.param(httpx.ConnectError("refused"), id="refused"),
    pytest.param(httpx.RemoteProtocolError("cut off"), id="cut off"),
    pytest.param(httpx.Response(500), id="500"),
    pytest.param(httpx.Response(429, json={"code": "TooManyRequests"}), id="429"),
    pytest.param(httpx.Response(200, text="<html>"), id="html"),
    pytest.param(httpx.Response(200, json=[]), id="list"),
    pytest.param(httpx.Response(200, json={"code": "Ok"}), id="no routes"),
    pytest.param(httpx.Response(200, json=osrm_answer() | {"routes": []}), id="empty routes"),
    pytest.param(httpx.Response(200, json=osrm_answer(geometry="\x01")), id="broken geometry"),
    pytest.param(httpx.Response(400, json={"code": "InvalidUrl"}), id="our mistake"),
]


def breaks(outside: Outside, host: str, how: httpx.Response | Exception) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if isinstance(how, Exception):
            raise how
        return how

    outside.answer(host, respond)


@pytest.mark.parametrize("how", BROKEN)
def test_only_service_fails(outside: Outside, how: httpx.Response | Exception) -> None:
    breaks(outside, OSRM, how)
    found = problem()
    assert (found.status_code, found.code) == (503, "routing_unavailable")
    response = exception_handler(found, {})
    assert response["Retry-After"] == "20"
    assert len(outside.requests) == 1  # no blind retries against a struggling free service
    outside.answer_json(OSRM, osrm_answer())  # the failure was not remembered
    assert get_route(CHICAGO, DALLAS).calls == 1


@pytest.mark.parametrize("how", BROKEN)
@pytest.mark.usefixtures("second_service")
def test_second_service_takes_over(outside: Outside, how: httpx.Response | Exception) -> None:
    breaks(outside, OSRM, how)
    result = get_route(CHICAGO, DALLAS)
    assert (result.calls, result.route.provider) == (2, "openrouteservice")
    assert result.route.distance_miles == pytest.approx(1000)
    request = outside.requests[1]
    assert request.url.path == "/openrouteservice/v2/directions/driving-car"
    assert request.headers["Authorization"] == "test-key"
    assert get_route(CHICAGO, DALLAS).calls == 0


@pytest.mark.usefixtures("second_service")
class TestSecondService:
    @pytest.fixture(autouse=True)
    def _first_is_down(self, outside: Outside) -> None:
        breaks(outside, OSRM, httpx.Response(500))

    @pytest.mark.parametrize("code", [2009, 2010])
    def test_no_route(self, outside: Outside, code: int) -> None:
        outside.answer_json(ORS, {"error": {"code": code, "message": "x"}}, status=404)
        assert problem().code == "no_route"

    @pytest.mark.parametrize(
        "how",
        [
            httpx.Response(403, json={"error": "Access to this API has been disallowed"}),
            httpx.Response(500, json={"error": {"code": 2099}}),
            httpx.Response(200, json={"routes": []}),
            httpx.Response(200, json=[]),
            httpx.Response(200, text="?"),
            httpx.ReadTimeout("slow"),
        ],
    )
    def test_both_down(self, outside: Outside, how: httpx.Response | Exception) -> None:
        breaks(outside, ORS, how)
        assert problem().code == "routing_unavailable"
        assert len(outside.requests) == 2

    def test_same_start_and_finish(self, outside: Outside) -> None:
        outside.answer_json(ORS, {"routes": [{"summary": {}, "geometry": LINE}]})
        assert get_route(CHICAGO, DALLAS).route.distance_miles == 0


def test_failing_service_is_left_alone_then_tried_again(outside: Outside, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(service.time, "monotonic", lambda: clock[0])
    breaks(outside, OSRM, httpx.Response(500))
    for _ in range(service.FAILURES_BEFORE_PAUSE + 5):
        assert problem().code == "routing_unavailable"
    assert len(outside.requests) == service.FAILURES_BEFORE_PAUSE

    clock[0] += service.PAUSE_SECONDS + 1
    assert problem().code == "routing_unavailable"  # one attempt, still broken, paused again
    assert problem().code == "routing_unavailable"
    assert len(outside.requests) == service.FAILURES_BEFORE_PAUSE + 1

    clock[0] += service.PAUSE_SECONDS + 1
    outside.answer_json(OSRM, osrm_answer())
    assert get_route(CHICAGO, DALLAS).calls == 1
    assert not service.health.is_paused("osrm")


def test_too_many_new_routes_at_once(outside: Outside, monkeypatch: pytest.MonkeyPatch) -> None:
    def busy(*args: object) -> None:
        raise limiter.TooBusy

    monkeypatch.setattr(limiter, "wait_for_turn", busy)
    found = problem()
    assert (found.status_code, found.code, found.retry_after) == (503, "busy", 5)
    assert outside.requests == []


def test_waiting_for_the_same_route_has_a_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    held = threading.Lock()
    held.acquire()
    monkeypatch.setattr(service, "_locks", [held])
    monkeypatch.setattr(service, "MAX_WAIT_FOR_SAME_ROUTE", 0.05)
    assert problem().code == "routing_unavailable"


def test_dead_cache_costs_calls_but_not_answers(outside: Outside, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: object) -> None:
        raise ConnectionError

    monkeypatch.setattr(cache, "get", broken)
    monkeypatch.setattr(cache, "set", broken)
    outside.answer_json(OSRM, osrm_answer())
    assert [get_route(CHICAGO, DALLAS).calls for _ in range(2)] == [1, 1]


def test_corrupt_cache_entry_is_replaced(outside: Outside) -> None:
    cache.set(service.cache.key_for(CHICAGO, DALLAS), ("old", "format"))
    outside.answer_json(OSRM, osrm_answer())
    assert [get_route(CHICAGO, DALLAS).calls for _ in range(2)] == [1, 0]


class TestRealSocket:
    """A real server that accepts the connection and never answers: the timeouts must really work."""

    @pytest.fixture
    def silent_server(self) -> Iterator[str]:
        with socket.create_server(("127.0.0.1", 0)) as server:
            yield f"http://127.0.0.1:{server.getsockname()[1]}"

    def test_silent_service(self, silent_server: str, monkeypatch: pytest.MonkeyPatch) -> None:
        with httpx.Client(timeout=httpx.Timeout(0.4), trust_env=False) as client:
            monkeypatch.setattr(service.OSRM.fetch.__globals__["client"], "get", client.get)
            monkeypatch.setattr(settings, "ROUTING_OSRM_URL", silent_server)
            started = time.monotonic()
            assert problem().code == "routing_unavailable"
            assert time.monotonic() - started < 2

    def test_configured_limits(self) -> None:
        assert http.TIMEOUT.connect == 3.0
        assert http.TIMEOUT.read == 8.0

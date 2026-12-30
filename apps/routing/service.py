"""Finds a route with as few outside calls as possible.

    known route              no call
    new route                one call
    first service fails      one more call, to the second service if there is one

Identical requests arriving together share one call. A service that keeps failing is left alone for a while, so
requests fail fast instead of each waiting for a timeout.
"""

import logging
import threading
import time
from dataclasses import dataclass

from django.conf import settings

from apps.common.errors import Problem
from apps.common.limits import outside_call

from . import cache, limiter
from .base import NoRoute, Point, Provider, ProviderFailed, Route
from .ors import OpenRouteService
from .osrm import OSRM

logger = logging.getLogger(__name__)

MAX_WAIT_FOR_TURN = 3.0
MAX_WAIT_FOR_SAME_ROUTE = 15.0
FAILURES_BEFORE_PAUSE = 3
PAUSE_SECONDS = 20.0


@dataclass(frozen=True, slots=True)
class RouteResult:
    route: Route
    calls: int


class _Health:
    """Counts failures in a row, per service."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, int] = {}
        self._paused_until: dict[str, float] = {}

    def is_paused(self, name: str) -> bool:
        with self._lock:
            return time.monotonic() < self._paused_until.get(name, 0.0)

    def succeeded(self, name: str) -> None:
        with self._lock:
            self._failures[name] = 0

    def failed(self, name: str) -> None:
        with self._lock:
            self._failures[name] = self._failures.get(name, 0) + 1
            # After a pause the count is still high, so one more failure is enough to pause again.
            if self._failures[name] >= FAILURES_BEFORE_PAUSE:
                self._paused_until[name] = time.monotonic() + PAUSE_SECONDS

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._paused_until.clear()


health = _Health()
# A fixed set of locks: two different routes rarely share one, and then only wait for each other.
_locks = [threading.Lock() for _ in range(256)]


def _providers() -> list[tuple[Provider, float]]:
    providers: list[tuple[Provider, float]] = [(OSRM(), settings.ROUTING_OSRM_INTERVAL)]
    if settings.ORS_API_KEY:
        # The free plan allows 40 calls a minute.
        providers.append((OpenRouteService(), 1.5))
    return providers


def _no_route() -> Problem:
    return Problem(400, "no_route", "There is no road route between these two places.")


def _unavailable() -> Problem:
    return Problem(
        503, "routing_unavailable", "The routing service is not answering. Please retry shortly.", retry_after=20
    )


def get_route(start: Point, finish: Point) -> RouteResult:
    key = cache.key_for(start, finish)
    if (known := _from_cache(key)) is not None:
        return known
    with outside_call():
        return _get_new(key, start, finish)


def _get_new(key: str, start: Point, finish: Point) -> RouteResult:
    lock = _locks[hash(key) % len(_locks)]
    if not lock.acquire(timeout=MAX_WAIT_FOR_SAME_ROUTE):
        raise _unavailable()
    try:
        # The request that held the lock may just have fetched this route.
        return _from_cache(key) or _fetch(key, start, finish)
    finally:
        lock.release()


def _from_cache(key: str) -> RouteResult | None:
    found, route = cache.get(key)
    if not found:
        return None
    if route is None:
        raise _no_route()
    return RouteResult(route, calls=0)


def _fetch(key: str, start: Point, finish: Point) -> RouteResult:
    calls = 0
    busy = False
    for provider, interval in _providers():
        if health.is_paused(provider.name):
            continue
        try:
            limiter.wait_for_turn(provider.name, interval, MAX_WAIT_FOR_TURN)
        except limiter.TooBusy:
            busy = True
            continue
        calls += 1
        started = time.perf_counter()
        try:
            route = provider.fetch(start, finish)
        except NoRoute:
            health.succeeded(provider.name)
            cache.put(key, None)
            raise _no_route() from None
        except ProviderFailed as exc:
            health.failed(provider.name)
            logger.warning("%s failed after %.1fs: %s", provider.name, time.perf_counter() - started, exc)
            continue
        health.succeeded(provider.name)
        logger.info("%s answered in %.2fs", provider.name, time.perf_counter() - started)
        cache.put(key, route)
        return RouteResult(route, calls)
    if busy and not calls:
        raise Problem(503, "busy", "Too many new routes at once. Please retry shortly.", retry_after=5)
    raise _unavailable()

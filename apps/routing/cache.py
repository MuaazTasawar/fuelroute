"""Remembers routes, including the fact that there is none. A broken cache never breaks a request."""

import logging
import zlib
from typing import Any

from apps.common import store

from .base import Point, Route

logger = logging.getLogger(__name__)

# Roads change slowly. An impossible trip may be a mistake on the map, so it is asked again sooner.
ROUTE_SECONDS = 7 * 24 * 3600
NO_ROUTE_SECONDS = 3600
_NO_ROUTE = "none"


def key_for(start: Point, finish: Point) -> str:
    # 5 decimals, about 1 metre: what the services are sent. Change v1 when the stored format changes.
    return "route:v1:" + ":".join(f"{value:.5f}" for value in (*start, *finish))


def get(key: str) -> tuple[bool, Route | None]:
    """Whether the answer is known, and the route if there is one."""
    value: Any = store.get(key)
    if value is None:
        return False, None
    if value == _NO_ROUTE:
        return True, None
    try:
        miles, seconds, polyline, provider = value
        return True, Route(miles, seconds, zlib.decompress(polyline).decode("ascii"), provider)
    except (TypeError, ValueError, zlib.error):
        logger.warning("Ignored an unreadable cached route", exc_info=True)
        return False, None


def put(key: str, route: Route | None) -> None:
    if route is None:
        store.put(key, _NO_ROUTE, NO_ROUTE_SECONDS)
    else:
        packed = zlib.compress(route.polyline.encode("ascii"), level=1)
        store.put(key, (route.distance_miles, route.duration_seconds, packed, route.provider), ROUTE_SECONDS)

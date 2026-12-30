"""OSRM. By default the free public server, which allows one request per second for reasonable use:
https://github.com/Project-OSRM/osrm-backend/wiki/Demo-server
"""

import httpx
from django.conf import settings

from apps.common.http import client

from .base import MAX_METERS_TO_ROAD, NoRoute, Point, Provider, ProviderFailed, Route, make_route


class OSRM(Provider):
    name = "osrm"

    def fetch(self, start: Point, finish: Point) -> Route:
        coordinates = ";".join(f"{longitude:.5f},{latitude:.5f}" for latitude, longitude in (start, finish))
        try:
            response = client.get(
                f"{settings.ROUTING_OSRM_URL}/route/v1/driving/{coordinates}",
                params={"overview": "full", "geometries": "polyline", "steps": "false", "generate_hints": "false"},
            )
            body = response.json()
            code = body["code"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise ProviderFailed(type(exc).__name__) from exc
        if code in ("NoRoute", "NoSegment"):
            raise NoRoute
        if response.status_code != 200 or code != "Ok":
            raise ProviderFailed(f"HTTP {response.status_code}, {code}")
        try:
            if any(waypoint["distance"] > MAX_METERS_TO_ROAD for waypoint in body["waypoints"]):
                raise NoRoute
            best = body["routes"][0]
            return make_route(best["distance"], best["duration"], best["geometry"], self.name)
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderFailed(f"unexpected answer: {exc!r}") from exc

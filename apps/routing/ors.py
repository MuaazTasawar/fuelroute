"""openrouteservice, an optional second service. Used only if ORS_API_KEY is set and OSRM fails."""

import httpx
from django.conf import settings

from apps.common.http import client

from .base import MAX_METERS_TO_ROAD, NoRoute, Point, Provider, ProviderFailed, Route, make_route

# "Route could not be found" and "Point was not found":
# https://giscience.github.io/openrouteservice/api-reference/error-codes
_NO_ROUTE_CODES = (2009, 2010)


class OpenRouteService(Provider):
    name = "openrouteservice"

    def fetch(self, start: Point, finish: Point) -> Route:
        try:
            response = client.post(
                f"{settings.ROUTING_ORS_URL}/v2/directions/driving-car",
                headers={"Authorization": settings.ORS_API_KEY},
                json={
                    "coordinates": [[longitude, latitude] for latitude, longitude in (start, finish)],
                    "radiuses": [MAX_METERS_TO_ROAD, MAX_METERS_TO_ROAD],
                    "instructions": False,
                },
            )
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderFailed(type(exc).__name__) from exc
        try:
            if response.status_code != 200:
                error = body.get("error")
                if isinstance(error, dict) and error.get("code") in _NO_ROUTE_CODES:
                    raise NoRoute
                raise ProviderFailed(f"HTTP {response.status_code}")
            best = body["routes"][0]
            summary = best["summary"]
            # Both are left out when the start and the finish are the same point.
            return make_route(summary.get("distance", 0), summary.get("duration", 0), best["geometry"], self.name)
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ProviderFailed(f"unexpected answer: {exc!r}") from exc

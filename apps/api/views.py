"""POST /api/v1/routes/: start and finish in, route and cheapest fuel stops out."""

import logging
import time
from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.urls import reverse
from drf_spectacular.utils import OpenApiExample, extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common import store
from apps.common.errors import Problem
from apps.common.limits import ClientThrottle, SafeJSONParser
from apps.places.gazetteer import Place, resolve
from apps.planner.plan import Plan, Stop, Vehicle, make_plan
from apps.planner.simplify import simplify
from apps.routing import cache as route_cache
from apps.routing.base import Route
from apps.routing.service import get_route
from apps.stations.index import StationIndex, get_index

from .serializers import ErrorSerializer, PlanSerializer, TripSerializer

logger = logging.getLogger(__name__)

PLAN_SECONDS = 24 * 3600
ATTRIBUTION = "Route and map data © OpenStreetMap contributors (openstreetmap.org/copyright)"


class RouteView(APIView):
    parser_classes = (SafeJSONParser,)
    throttle_classes = (ClientThrottle,)

    @extend_schema(
        operation_id="plan_route",
        summary="Plan a trip with the cheapest fuel stops",
        description=(
            "Finds the driving route between two places in the USA and the fuel stops that cost least, for a truck "
            "that drives 500 miles on a tank at 10 miles per gallon.\n\n"
            "A new route needs one call to a routing service. A route asked for before needs none."
        ),
        request=TripSerializer,
        responses={200: PlanSerializer} | dict.fromkeys((400, 413, 415, 429, 503), ErrorSerializer),
        examples=[
            OpenApiExample("Cities", {"start": "New York, NY", "finish": "Los Angeles, CA"}, request_only=True),
            OpenApiExample(
                "Coordinates, half a tank",
                {"start": "41.8781, -87.6298", "finish": "32.7767, -96.7970", "starting_fuel_gallons": 25},
                request_only=True,
            ),
        ],
    )
    def post(self, request: Request) -> Response:
        started = time.perf_counter()
        trip = TripSerializer(data=request.data)
        trip.is_valid(raise_exception=True)
        start = _resolve(trip.validated_data["start"], "start")
        finish = _resolve(trip.validated_data["finish"], "finish")
        if (start.latitude, start.longitude) == (finish.latitude, finish.longitude):
            raise Problem(400, "same_place", "The start and the finish are the same place.")

        # Before the route, so that a database problem does not cost a call to the routing service.
        index = get_index()
        if not len(index):
            logger.error("No stations in the database: run import_stations")
            raise Problem(503, "no_stations", "Fuel prices are not loaded yet.", retry_after=30)

        vehicle = _vehicle(trip.validated_data.get("starting_fuel_gallons"))
        answer, routing_calls = _plan(start, finish, vehicle, index)
        took_ms = round((time.perf_counter() - started) * 1000)
        body = {
            "start": _place(start),
            "finish": _place(finish),
            "summary": answer["summary"],
            "fuel_stops": answer["fuel_stops"],
            "vehicle": answer["vehicle"],
            "map_url": request.build_absolute_uri(_map_path(trip.validated_data)),
            "meta": {
                "routing_calls": routing_calls,
                "address_calls": start.outside_calls + finish.outside_calls,
                **answer["meta"],
                "took_ms": took_ms,
            },
            "attribution": ATTRIBUTION,
            # Last, because it is by far the longest part.
            "geometry": answer["geometry"],
        }
        # No places here: a street address is personal.
        logger.info(
            "Planned %.0f miles, %d stops, %d outside calls, %d ms",
            answer["summary"]["distance_miles"],
            answer["summary"]["fuel_stops"],
            routing_calls + start.outside_calls + finish.outside_calls,
            took_ms,
        )
        return Response(body)


def _resolve(text: str, field: str) -> Place:
    try:
        return resolve(text)
    except Problem as problem:
        if problem.status_code == 400:
            problem.details = {"field": field, **(problem.details or {})}
        raise


def _vehicle(starting_fuel_gallons: float | None) -> Vehicle:
    tank = settings.VEHICLE_RANGE_MILES / settings.VEHICLE_MILES_PER_GALLON
    return Vehicle(
        range_miles=settings.VEHICLE_RANGE_MILES,
        miles_per_gallon=settings.VEHICLE_MILES_PER_GALLON,
        start_fuel=1.0 if starting_fuel_gallons is None else starting_fuel_gallons / tank,
        stop_cost=settings.FUEL_STOP_COST,
    )


def _map_path(trip: dict[str, Any]) -> str:
    # After the #, so browsers never send the places to a server, and they stay out of every access log.
    return f"{reverse('map')}#{urlencode(trip)}"


def _place(place: Place) -> dict[str, Any]:
    return {"label": place.label, "latitude": place.latitude, "longitude": place.longitude}


def _stop(order: int, stop: Stop) -> dict[str, Any]:
    station = stop.station
    return {
        "order": order,
        "station": {
            "id": station.opis_id,
            "name": station.name,
            "address": station.address,
            "city": station.city,
            "state": station.state,
            "latitude": station.latitude,
            "longitude": station.longitude,
            "position": "exit" if station.precision == station.Precision.EXIT else "town",
        },
        "mile": round(stop.mile, 1),
        "gallons_on_arrival": float(stop.gallons_on_arrival),
        "gallons": float(stop.gallons),
        "price_per_gallon": float(stop.price),
        "cost": float(stop.cost),
    }


def _plan(start: Place, finish: Place, vehicle: Vehicle, index: StationIndex) -> tuple[dict[str, Any], int]:
    """The part of the answer that depends only on the arguments, and the calls to the routing service it took.

    Remembered as a whole, because working it out takes a hundred times longer than looking it up. New prices change
    the version of the index, and with it the key. Change v1 when the content changes.
    """
    ends = (start.latitude, start.longitude), (finish.latitude, finish.longitude)
    settled = f"{index.version}:{vehicle.range_miles}:{vehicle.miles_per_gallon}:{vehicle.stop_cost}"
    key = f"plan:v1:{settled}:{vehicle.start_fuel}:{route_cache.key_for(*ends)}"
    if (known := store.get(key)) is not None:
        if "refused" in known:
            raise Problem(*known["refused"])
        return known, 0
    result = get_route(*ends)
    try:
        plan = make_plan(result.route, index, vehicle)
    except Problem as problem:
        # "No station in range" takes as long to find out as a plan does.
        refused = problem.status_code, problem.code, problem.message, problem.details
        store.put(key, {"refused": refused}, PLAN_SECONDS)
        raise
    answer = _answer(result.route, plan, vehicle)
    store.put(key, answer, PLAN_SECONDS)
    return answer, result.calls


def _answer(route: Route, plan: Plan, vehicle: Vehicle) -> dict[str, Any]:
    tank = vehicle.range_miles / vehicle.miles_per_gallon
    return {
        "summary": {
            "distance_miles": round(route.distance_miles, 1),
            "duration_hours": round(route.duration_seconds / 3600, 1),
            "fuel_stops": len(plan.stops),
            "total_fuel_cost": float(plan.total_cost),
            "total_fuel_cost_with_starting_fuel": float(plan.cost_with_starting_fuel),
            "gallons_bought": float(plan.gallons_bought),
            "gallons_used": float(plan.gallons_used),
        },
        "fuel_stops": [_stop(order, stop) for order, stop in enumerate(plan.stops, start=1)],
        "vehicle": {
            "range_miles": vehicle.range_miles,
            "miles_per_gallon": vehicle.miles_per_gallon,
            "tank_gallons": tank,
            "starting_fuel_gallons": round(vehicle.start_fuel * tank, 3),
        },
        "meta": {"routing_service": route.provider, "stations_considered": plan.stations_considered},
        "geometry": {"type": "LineString", "coordinates": simplify(route.points)[:, ::-1].round(5).tolist()},
    }

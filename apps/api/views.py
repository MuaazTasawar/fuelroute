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

from apps.common.errors import Problem
from apps.places.gazetteer import Place, resolve
from apps.planner.plan import Plan, Stop, Vehicle, make_plan
from apps.planner.simplify import simplify
from apps.routing.service import RouteResult, get_route
from apps.stations.index import get_index

from .serializers import ErrorSerializer, PlanSerializer, TripSerializer

logger = logging.getLogger(__name__)

ATTRIBUTION = "Route and map data © OpenStreetMap contributors (openstreetmap.org/copyright)"


class RouteView(APIView):
    @extend_schema(
        operation_id="plan_route",
        summary="Plan a trip with the cheapest fuel stops",
        description=(
            "Finds the driving route between two places in the USA and the fuel stops that cost least, for a truck "
            "that drives 500 miles on a tank at 10 miles per gallon.\n\n"
            "A new route needs one call to a routing service. A route asked for before needs none."
        ),
        request=TripSerializer,
        responses={200: PlanSerializer, 400: ErrorSerializer, 503: ErrorSerializer},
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
        result = get_route((start.latitude, start.longitude), (finish.latitude, finish.longitude))
        plan = make_plan(result.route, index, vehicle)
        body = _body(start, finish, result, plan, vehicle)
        body["map_url"] = request.build_absolute_uri(_map_path(trip.validated_data))
        took_ms = round((time.perf_counter() - started) * 1000)
        body["meta"]["took_ms"] = took_ms
        # No places here: a street address is personal.
        logger.info(
            "Planned %.0f miles, %d stops, %d outside calls, %d ms",
            result.route.distance_miles,
            len(plan.stops),
            result.calls + start.outside_calls + finish.outside_calls,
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


def _body(start: Place, finish: Place, result: RouteResult, plan: Plan, vehicle: Vehicle) -> dict[str, Any]:
    route = result.route
    tank = vehicle.range_miles / vehicle.miles_per_gallon
    line = simplify(route.points)
    return {
        "start": _place(start),
        "finish": _place(finish),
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
        "map_url": "",
        "meta": {
            "routing_calls": result.calls,
            "address_calls": start.outside_calls + finish.outside_calls,
            "routing_service": route.provider,
            "stations_considered": plan.stations_considered,
            "took_ms": 0,
        },
        "attribution": ATTRIBUTION,
        # Last, because it is by far the longest part.
        "geometry": {"type": "LineString", "coordinates": line[:, ::-1].round(5).tolist()},
    }

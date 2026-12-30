"""From a route to a fuel plan a person can follow."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

import numpy as np

from apps.common.errors import Problem
from apps.routing.base import Route
from apps.stations.index import StationIndex
from apps.stations.models import Station

from .corridor import stations_along
from .optimizer import OutOfReach, cheapest_stops

_CENT = Decimal("0.01")
_MILLIGALLON = Decimal("0.001")


@dataclass(frozen=True, slots=True)
class Vehicle:
    range_miles: float = 500.0
    miles_per_gallon: float = 10.0
    # Share of a full tank at the start. The brief does not say; a truck normally leaves its base full.
    start_fuel: float = 1.0
    # What a stop is worth avoiding, in dollars. It keeps the plan from stopping to save a few cents. It only steers
    # the choice and is never part of a reported cost.
    stop_cost: float = 5.0


@dataclass(frozen=True, slots=True)
class Stop:
    station: Station
    mile: float
    miles_off_route: float
    gallons_on_arrival: Decimal
    gallons: Decimal
    price: Decimal
    cost: Decimal


@dataclass(frozen=True, slots=True)
class Plan:
    stops: tuple[Stop, ...]
    total_cost: Decimal  # paid at the stops
    gallons_bought: Decimal
    gallons_used: Decimal
    # The starting fuel is not free either. This adds it at the average price along the route.
    cost_with_starting_fuel: Decimal
    stations_considered: int


def _gallons(miles: float, vehicle: Vehicle) -> Decimal:
    return Decimal(miles / vehicle.miles_per_gallon).quantize(_MILLIGALLON, ROUND_HALF_UP)


def make_plan(route: Route, index: StationIndex, vehicle: Vehicle) -> Plan:
    corridor = stations_along(route, index)
    price_per_mile = corridor.price / vehicle.miles_per_gallon
    # Leaving the route and coming back burns fuel too.
    stop_cost = vehicle.stop_cost + 2 * corridor.off_route * price_per_mile
    found = cheapest_stops(
        corridor.mile,
        price_per_mile,
        stop_cost,
        route.distance_miles,
        vehicle.range_miles,
        vehicle.start_fuel * vehicle.range_miles,
    )
    if isinstance(found, OutOfReach):
        raise Problem(
            400,
            "no_station_in_range",
            f"No listed station can be reached between mile {found.from_mile:.0f} and mile {found.to_mile:.0f}.",
            {"from_mile": round(found.from_mile, 1), "to_mile": round(found.to_mile, 1)},
        )

    stops = []
    for purchase in found:
        station = index.stations[corridor.row[purchase.station]]
        gallons = _gallons(purchase.bought, vehicle)
        stops.append(
            Stop(
                station=station,
                mile=float(corridor.mile[purchase.station]),
                miles_off_route=float(corridor.off_route[purchase.station]),
                gallons_on_arrival=_gallons(purchase.fuel_on_arrival, vehicle),
                gallons=gallons,
                price=station.price,
                cost=(gallons * station.price).quantize(_CENT, ROUND_HALF_UP),
            )
        )
    # Sums of the rounded lines, so that a reader who adds them up gets the same total.
    total = sum((stop.cost for stop in stops), Decimal("0.00"))
    bought = sum((stop.gallons for stop in stops), Decimal("0.000"))
    used = _gallons(route.distance_miles, vehicle)
    average = Decimal(float(np.mean(corridor.price if len(corridor.price) else index.price)))
    from_tank = max(used - bought, Decimal(0))
    return Plan(
        stops=tuple(stops),
        total_cost=total,
        gallons_bought=bought,
        gallons_used=used,
        cost_with_starting_fuel=(total + from_tank * average).quantize(_CENT, ROUND_HALF_UP),
        stations_considered=len(corridor.row),
    )

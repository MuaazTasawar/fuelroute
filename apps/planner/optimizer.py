"""The cheapest places to buy fuel along a line, exactly.

The problem
    Stations lie at known miles, each with a price. The tank holds enough for `capacity` miles, and `start_fuel`
    miles are in it. Choose where to stop and how much to buy, so that the tank never runs dry and the money spent
    plus a fixed cost for each stop is as low as possible.

Why few cases are enough
    Between two stops in a row, some optimal plan either fills the tank at the first or reaches the second empty.
    Otherwise a gallon could move from the dearer stop to the cheaper one until one of those is true, or until one
    of the two stops buys nothing and disappears.

So a truck arrives at a station either empty, or with what is left of a full tank from an earlier stop, or with what
is left from the start. For station j, with x the miles to a later place k:

    empty[j]   lowest cost to arrive at j with nothing left
    full[j]    lowest cost to leave j with a full tank

    buying at j, having arrived with f miles left:
        enough for k:  empty[k] = min over f <= x of  arrive(f) + price * (x - f) + stop cost
        a full tank:   full[j]  = min over f of       arrive(f) + price * (capacity - f) + stop cost

`arrive(f) - price * f` is all that depends on f, and the ways to arrive are already sorted by f, so a running
minimum answers every k at once. The work grows with stations times stations within one tank, not with their square.
"""

from dataclasses import dataclass

import numpy as np

from .geometry import Floats

# Miles. Absorbs rounding, so that a station exactly one tank away counts as reachable.
_TOLERANCE = 1e-6

_EMPTY, _FROM_START = 0, 1  # ways to arrive; way 2 + n is "full tank at the n-th station within reach"


@dataclass(frozen=True, slots=True)
class Purchase:
    station: int
    fuel_on_arrival: float  # miles
    bought: float  # miles


@dataclass(frozen=True, slots=True)
class OutOfReach:
    """The first stretch that cannot be crossed: from the last reachable place to the next one with fuel."""

    from_mile: float
    to_mile: float


def cheapest_stops(
    miles: Floats,
    price_per_mile: Floats,
    stop_cost: Floats,
    distance: float,
    capacity: float,
    start_fuel: float,
) -> tuple[Purchase, ...] | OutOfReach:
    """`miles` must be sorted. Prices must be above zero."""
    start_fuel = min(start_fuel, capacity)
    if start_fuel + _TOLERANCE >= distance:
        return ()
    if gap := _first_gap(miles, distance, capacity, start_fuel):
        return gap

    count = len(miles)
    # The finish is one more place to reach empty: fuel left over there is money wasted.
    place = np.append(miles, distance)
    empty = np.full(count + 1, np.inf)
    empty_from = np.full((count + 1, 2), -1, dtype=np.int64)  # the station before, and how the truck arrived there
    full = np.full(count, np.inf)
    full_arrival = np.zeros(count, dtype=np.int64)
    first_in_reach = np.searchsorted(place, place - capacity - _TOLERANCE)
    last_in_reach = np.searchsorted(place, place + capacity + _TOLERANCE, side="right")

    for j in range(count):
        before = slice(first_in_reach[j], j)
        fuel = np.concatenate(
            ([0.0, max(start_fuel - place[j], 0.0)], np.maximum(capacity - (place[j] - place[before]), 0.0))
        )
        from_start = 0.0 if start_fuel + _TOLERANCE >= place[j] else np.inf
        arrive = np.concatenate(([empty[j], from_start], full[before]))
        value = arrive - price_per_mile[j] * fuel
        lowest = np.minimum.accumulate(value)
        if lowest[-1] == np.inf:
            continue
        # Which way of arriving gave the running minimum
        way = np.maximum.accumulate(np.where(value == lowest, np.arange(len(value)), 0))

        full[j] = lowest[-1] + price_per_mile[j] * capacity + stop_cost[j]
        full_arrival[j] = way[-1]

        ahead = slice(j + 1, last_in_reach[j])
        needed = place[ahead] - place[j]
        usable = np.searchsorted(fuel, needed, side="right") - 1
        cost = lowest[usable] + price_per_mile[j] * needed + stop_cost[j]
        better = np.flatnonzero(cost < empty[ahead])
        empty[better + j + 1] = cost[better]
        empty_from[better + j + 1, 0] = j
        empty_from[better + j + 1, 1] = way[usable[better]]

    return _trace_back(place, empty_from, full_arrival, first_in_reach, capacity, start_fuel)


def _trace_back(
    place: Floats,
    empty_from: np.ndarray,
    full_arrival: np.ndarray,
    first_in_reach: np.ndarray,
    capacity: float,
    start_fuel: float,
) -> tuple[Purchase, ...]:
    purchases: list[Purchase] = []
    station, arrival = (int(value) for value in empty_from[-1])
    leaves_with = float(place[-1] - place[station])
    while True:
        if arrival == _EMPTY:
            before = int(empty_from[station, 0])
            fuel, before_leaves_with = 0.0, float(place[station] - place[before])
            before_arrival = int(empty_from[station, 1])
        elif arrival == _FROM_START:
            fuel = max(start_fuel - float(place[station]), 0.0)
            purchases.append(Purchase(station, fuel, leaves_with - fuel))
            # With no cost for stopping, a plan can pass through a station and buy nothing.
            return tuple(purchase for purchase in reversed(purchases) if purchase.bought > _TOLERANCE)
        else:
            before = int(first_in_reach[station]) + arrival - 2
            fuel, before_leaves_with = max(capacity - float(place[station] - place[before]), 0.0), capacity
            before_arrival = int(full_arrival[before])
        purchases.append(Purchase(station, fuel, leaves_with - fuel))
        station, arrival, leaves_with = before, before_arrival, before_leaves_with


def _first_gap(miles: Floats, distance: float, capacity: float, start_fuel: float) -> OutOfReach | None:
    places = np.concatenate(([0.0], miles, [distance]))
    reach = np.concatenate(([start_fuel], np.full(len(miles), capacity)))
    # Filling up everywhere gets as far as is possible at all.
    furthest = np.maximum.accumulate(places[:-1] + reach)
    stuck = np.flatnonzero(furthest + _TOLERANCE < places[1:])
    if not len(stuck):
        return None
    return OutOfReach(float(places[stuck[0]]), float(places[stuck[0] + 1]))

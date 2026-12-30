"""The optimizer against a second, deliberately simple solver, and rules that must hold for every trip."""

import random

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from apps.planner.optimizer import OutOfReach, Purchase, cheapest_stops

# Miles, and dollars. The optimizer forgives a millionth of a mile per stop, and a trip has many.
SLACK = 1e-3

type Trip = tuple[list[int], list[int], list[int], int, int, int]


def brute_force(
    miles: list[int], prices: list[int], stops: list[int], distance: int, capacity: int, start: int
) -> int | None:
    """Tries every whole mile of fuel at every station. Slow, and simple enough to trust by reading it.

    When every distance is a whole number some best plan is too, so nothing is lost by looking only at those.
    """
    costs = {start: 0}  # fuel in the tank -> least money spent to have it here
    here = 0
    for mile, price, stop in zip(miles, prices, stops, strict=True):
        arrived = {fuel - (mile - here): cost for fuel, cost in costs.items() if fuel >= mile - here}
        here = mile
        costs = dict(arrived)
        for fuel, cost in arrived.items():
            for bought in range(1, capacity - fuel + 1):
                total = cost + stop + price * bought
                if total < costs.get(fuel + bought, total + 1):
                    costs[fuel + bought] = total
    finished = [cost for fuel, cost in costs.items() if fuel >= distance - here]
    return min(finished) if finished else None


def optimizer(trip: Trip) -> tuple[Purchase, ...] | OutOfReach:
    miles, prices, stops, distance, capacity, start = trip
    as_floats = (np.array(values, dtype=np.float64) for values in (miles, prices, stops))
    return cheapest_stops(*as_floats, distance, capacity, start)


def cost_of(plan: tuple[Purchase, ...], trip: Trip) -> float:
    """Drives the plan, checking the tank on the way, and adds up the bill."""
    miles, prices, stops, distance, capacity, start = trip
    fuel, here, bill = float(start), 0.0, 0.0
    for purchase in plan:
        fuel -= miles[purchase.station] - here
        here = miles[purchase.station]
        assert fuel >= -SLACK, "ran dry before a stop"
        assert fuel == pytest.approx(purchase.fuel_on_arrival, abs=SLACK)
        assert purchase.bought > 0
        fuel += purchase.bought
        assert fuel <= capacity + SLACK, "more than the tank holds"
        bill += prices[purchase.station] * purchase.bought + stops[purchase.station]
    assert fuel - (distance - here) >= -SLACK, "ran dry before the finish"
    return bill


def random_trip(rng: random.Random) -> Trip:
    capacity = rng.randint(3, 25)
    distance = rng.randint(1, 80)
    count = rng.randint(0, 12)
    miles = sorted(rng.randint(0, distance) for _ in range(count))
    prices = [rng.randint(1, rng.choice((3, 10, 50))) for _ in range(count)]  # few values give many ties
    highest = rng.choice((0, 0, 5, 60))
    stops = [rng.randint(0, highest) for _ in range(count)]
    return miles, prices, stops, distance, capacity, rng.randint(0, capacity)


@pytest.mark.parametrize("seed", range(20))
def test_same_cost_as_brute_force(seed: int) -> None:
    rng = random.Random(seed)
    solved = 0
    for _ in range(250):
        trip = random_trip(rng)
        expected, found = brute_force(*trip), optimizer(trip)
        if expected is None:
            assert isinstance(found, OutOfReach), trip
        else:
            assert not isinstance(found, OutOfReach), trip
            assert cost_of(found, trip) == pytest.approx(expected), trip
            solved += bool(found)
    assert solved > 50  # the sample really exercises the solver


# Realistic sizes with fractions, which brute force cannot check.
stations = st.lists(
    st.tuples(st.floats(0, 3000), st.floats(2.5, 6.5), st.floats(0, 20)),
    max_size=60,
    unique_by=lambda station: station[0],
).map(sorted)
trips = st.builds(
    lambda rows, distance, capacity, share: (
        [r[0] for r in rows if r[0] <= distance],
        [r[1] for r in rows if r[0] <= distance],
        [r[2] for r in rows if r[0] <= distance],
        distance,
        capacity,
        capacity * share,
    ),
    stations,
    st.floats(1, 3000),
    st.floats(100, 1000),
    st.floats(0, 1),
)


@settings(max_examples=400, deadline=None, database=None)
@given(trips)
def test_every_plan_can_be_driven(trip: Trip) -> None:
    found = optimizer(trip)
    if isinstance(found, OutOfReach):
        assert found.to_mile - found.from_mile > 0
    else:
        cost_of(found, trip)
        order = [purchase.station for purchase in found]
        assert order == sorted(set(order))


@settings(max_examples=300, deadline=None, database=None)
@given(trips, st.floats(1.0, 2.0))
def test_a_bigger_tank_never_costs_more(trip: Trip, factor: float) -> None:
    found = optimizer(trip)
    if isinstance(found, OutOfReach):
        return
    bigger = (*trip[:4], trip[4] * factor, trip[5])
    roomier = optimizer(bigger)
    assert not isinstance(roomier, OutOfReach)
    assert cost_of(roomier, bigger) <= cost_of(found, trip) + SLACK


@settings(max_examples=300, deadline=None, database=None)
@given(trips, st.data())
def test_another_station_never_costs_more(trip: Trip, data: st.DataObject) -> None:
    miles, prices, stops, *rest = trip
    if not miles:
        return
    gone = data.draw(st.integers(0, len(miles) - 1))
    fewer = tuple([v for n, v in enumerate(values) if n != gone] for values in (miles, prices, stops))
    without = optimizer((*fewer, *rest))
    if isinstance(without, OutOfReach):
        return
    found = optimizer(trip)
    assert not isinstance(found, OutOfReach)
    assert cost_of(found, trip) <= cost_of(without, (*fewer, *rest)) + SLACK

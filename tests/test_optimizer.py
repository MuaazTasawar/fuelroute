"""The fuel optimizer on trips small enough to check by hand, and the plan built from it."""

import time
from decimal import Decimal

import numpy as np
import pytest

from apps.common.errors import Problem
from apps.planner.optimizer import OutOfReach, cheapest_stops
from apps.planner.plan import Vehicle, make_plan
from apps.routing.base import Route
from apps.stations.index import StationIndex
from apps.stations.models import Station
from tests.test_routing import encode


def solve(
    stations: list[tuple[float, float]],
    distance: float,
    start: float = 500,
    stop_cost: float = 0.0,
    capacity: float = 500,
) -> list[tuple[int, float]] | OutOfReach:
    """Stations are (mile, price). Answers (station, miles of fuel bought)."""
    miles, prices = (np.array([s[n] for s in stations], dtype=float) for n in (0, 1))
    found = cheapest_stops(miles, prices, np.full(len(stations), stop_cost), distance, capacity, start)
    if isinstance(found, OutOfReach):
        return found
    return [(purchase.station, pytest.approx(purchase.bought)) for purchase in found]


class TestByHand:
    def test_no_stop_when_the_tank_is_enough(self) -> None:
        assert solve([(100, 3.0)], 500) == []
        assert solve([], 500) == []

    def test_buys_only_what_is_needed(self) -> None:
        assert solve([(300, 3.0)], 700) == [(0, 200)]

    def test_picks_the_cheaper_of_two(self) -> None:
        assert solve([(300, 3.5), (400, 3.0)], 700) == [(1, 200)]

    def test_dear_station_gets_just_enough_to_reach_the_cheap_one(self) -> None:
        assert solve([(450, 4.0), (900, 3.0)], 1300) == [(0, 400), (1, 400)]

    def test_cheap_station_gets_a_full_tank_before_a_dear_one(self) -> None:
        # 50 left on arrival, so 450 fills it. That reaches the dear one with 50, and 450 more reach the finish.
        assert solve([(450, 3.0), (900, 4.0)], 1400) == [(0, 450), (1, 450)]

    def test_empty_start_needs_a_station_at_the_start(self) -> None:
        assert solve([(0, 3.0)], 400, start=0) == [(0, 400)]
        assert solve([(10, 3.0)], 400, start=0) == OutOfReach(0, 10)

    def test_stop_cost_avoids_a_pointless_stop(self) -> None:
        assert solve([(400, 2.99), (450, 3.00)], 940, stop_cost=0) == [(0, 400), (1, 40)]
        assert solve([(400, 2.99), (450, 3.00)], 940, stop_cost=5) == [(1, 440)]

    def test_station_exactly_one_tank_away(self) -> None:
        assert solve([(500, 3.0), (1000, 3.0)], 1500) == [(0, 500), (1, 500)]

    def test_two_stations_at_the_same_mile(self) -> None:
        assert solve([(400, 3.2), (400, 3.0), (400, 3.1)], 800) == [(1, 300)]

    @pytest.mark.parametrize(
        ("stations", "gap"),
        [
            ([], OutOfReach(0, 1200)),
            ([(501, 3.0)], OutOfReach(0, 501)),
            ([(300, 3.0)], OutOfReach(300, 1200)),
            ([(300, 3.0), (801, 3.0)], OutOfReach(300, 801)),
            ([(100, 3.0), (200, 3.0), (701, 3.0)], OutOfReach(200, 701)),
        ],
    )
    def test_gap_is_reported(self, stations: list[tuple[float, float]], gap: OutOfReach) -> None:
        assert solve(stations, 1200) == gap

    def test_starting_fuel_cannot_exceed_the_tank(self) -> None:
        assert solve([(300, 3.0)], 700, start=9999) == [(0, 200)]

    def test_more_stations_than_any_real_route_is_fast(self) -> None:
        rng = np.random.default_rng(1)
        miles, prices = np.sort(rng.uniform(0, 3000, 2000)), rng.uniform(2.7, 5, 2000)
        started = time.thread_time()  # working time only, so other programs do not count
        assert cheapest_stops(miles, prices, np.full(2000, 5.0), 3000, 500, 500)
        assert time.thread_time() - started < 2.0


def straight_route(miles: float) -> Route:
    """West along the 40th parallel from longitude -80, one degree being about 52.9 miles."""
    degrees = miles / 52.93
    points = [(40.0, -80.0 - degrees * n / 400) for n in range(401)]
    return Route(miles, miles * 60, encode(points), "test")


def index_of(*stations: tuple[float, str]) -> StationIndex:
    """Stations as (mile on the straight route, price)."""
    rows = tuple(
        Station(opis_id=n, name=f"S{n}", price=Decimal(price), latitude=40.0, longitude=-80.0 - mile / 52.93)
        for n, (mile, price) in enumerate(stations)
    )
    return StationIndex(
        1,
        np.array([s.opis_id for s in rows], dtype=np.int64),
        np.array([s.latitude for s in rows], dtype=np.float64),
        np.array([s.longitude for s in rows], dtype=np.float64),
        np.array([float(s.price) for s in rows], dtype=np.float64),
        np.ones(len(rows), dtype=np.bool_),
        rows,
    )


class TestPlan:
    def test_money_and_gallons(self) -> None:
        plan = make_plan(straight_route(880), index_of((200, "3.5000"), (400, "3.0000")), Vehicle())
        (stop,) = plan.stops
        assert stop.station.name == "S1"
        assert stop.mile == pytest.approx(400, abs=0.5)
        assert stop.miles_off_route < 0.1
        assert stop.gallons == Decimal("38.000")
        assert (stop.cost, plan.total_cost) == (Decimal("114.00"), Decimal("114.00"))
        assert (plan.gallons_bought, plan.gallons_used) == (Decimal("38.000"), Decimal("88.000"))
        # 50 gallons from the first tank, at the average of 3.25
        assert plan.cost_with_starting_fuel == Decimal("276.50")
        assert plan.stations_considered == 2

    def test_total_is_the_sum_of_the_lines(self) -> None:
        stations = index_of(*((n * 77.7, f"3.{n:02}37") for n in range(1, 40)))
        plan = make_plan(straight_route(2900), stations, Vehicle())
        assert len(plan.stops) >= 5
        assert plan.total_cost == sum(stop.cost for stop in plan.stops)
        assert plan.gallons_bought + 50 == pytest.approx(plan.gallons_used, abs=Decimal("0.01"))

    def test_short_trip_costs_nothing_at_the_pump(self) -> None:
        plan = make_plan(straight_route(300), index_of((100, "3.0000")), Vehicle())
        assert plan.stops == ()
        assert plan.total_cost == 0
        assert plan.cost_with_starting_fuel == Decimal("90.00")

    def test_starting_with_half_a_tank(self) -> None:
        plan = make_plan(straight_route(400), index_of((100, "3.0000")), Vehicle(start_fuel=0.5))
        assert [stop.gallons for stop in plan.stops] == [Decimal("15.000")]
        assert plan.stops[0].gallons_on_arrival == pytest.approx(Decimal(15), abs=Decimal("0.1"))

    def test_other_vehicle(self) -> None:
        vehicle = Vehicle(range_miles=300, miles_per_gallon=6)
        plan = make_plan(straight_route(500), index_of((250, "3.0000")), vehicle)
        assert plan.stops[0].gallons == pytest.approx(Decimal("33.333"), abs=Decimal("0.001"))

    def test_no_station_in_reach_is_explained(self) -> None:
        with pytest.raises(Problem) as caught:
            make_plan(straight_route(1500), index_of((300, "3.0000")), Vehicle())
        assert (caught.value.status_code, caught.value.code) == (400, "no_station_in_range")
        assert "between mile 300 and mile 1500" in caught.value.message

    def test_no_stations_at_all_on_a_short_trip(self) -> None:
        far_away = index_of((5000, "3.0000"))
        plan = make_plan(straight_route(100), far_away, Vehicle())
        assert (plan.stops, plan.stations_considered) == ((), 0)
        assert plan.cost_with_starting_fuel == Decimal("30.00")

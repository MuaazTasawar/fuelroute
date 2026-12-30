"""Distances to a route, checked against the great-circle formula and against looking at every point."""

import numpy as np
import pytest

from apps.planner.corridor import EXIT_LIMIT_MILES, TOWN_LIMIT_MILES, stations_along
from apps.planner.geometry import Path, make_path, nearest_on_path
from apps.planner.simplify import TOLERANCE_MILES, simplify
from apps.routing.base import Route
from apps.stations.index import StationIndex
from apps.stations.locate import miles_between
from tests.test_optimizer import index_of, straight_route
from tests.test_routing import encode


def wandering_route(seed: int, steps: int = 6000) -> np.ndarray:
    """A road-like line across the country, with a point about every 0.1 to 0.7 miles."""
    rng = np.random.default_rng(seed)
    heading = np.cumsum(rng.normal(0, 0.05, steps)) + rng.uniform(0, 6.28)
    length = rng.uniform(0.002, 0.01, steps)
    latitude = 39 + np.cumsum(np.sin(heading) * length) * 0.5
    longitude = -98 + np.cumsum(np.cos(heading) * length)
    return np.column_stack((latitude, longitude))


class TestPath:
    def test_keeps_the_ends_and_the_total(self) -> None:
        points = wandering_route(1)
        path = make_path(points, 2000.0)
        assert (path.latitude[0], path.longitude[-1]) == (points[0, 0], points[-1, 1])
        assert path.mile[0] == 0
        assert path.mile[-1] == pytest.approx(2000)
        assert (np.diff(path.mile) >= 0).all()
        assert np.diff(path.mile).max() < 0.4  # even spacing, however the service spaced its points

    def test_start_equal_to_finish(self) -> None:
        path = make_path(np.array([[40.0, -80.0], [40.0, -80.0]]), 0.0)
        near = nearest_on_path(path, np.array([40.01, 45.0]), np.array([-80.0, -80.0]), 5)
        assert near.distance.tolist() == [pytest.approx(0.69, abs=0.01), np.inf]


class TestNearest:
    @pytest.mark.parametrize("seed", range(6))
    def test_agrees_with_checking_every_point(self, seed: int) -> None:
        points = wandering_route(seed)
        rng = np.random.default_rng(seed + 100)
        near_route = points[rng.integers(0, len(points), 150)] + rng.normal(0, 0.05, (150, 2))
        path = make_path(points, 1000.0)
        found = nearest_on_path(path, near_route[:, 0], near_route[:, 1], 5.0)
        for n, (latitude, longitude) in enumerate(near_route):
            nearby = points[np.abs(points - (latitude, longitude)).max(axis=1) < 0.2]
            true = min((miles_between((latitude, longitude), (p[0], p[1])) for p in nearby), default=np.inf)
            if found.distance[n] == np.inf:
                assert true > 4.9
            else:
                # The route's points are up to 0.7 miles apart, so the nearest point can be a little further away.
                assert -0.15 < true - found.distance[n] < 0.4

    def test_mile_is_where_the_station_is(self) -> None:
        route = straight_route(1000)
        path = make_path(route.points, 1000)
        near = nearest_on_path(path, np.array([40.0, 40.02]), np.array([-80 - 250 / 52.93, -80 - 700 / 52.93]), 5)
        assert near.mile.tolist() == [pytest.approx(250, abs=0.3), pytest.approx(700, abs=0.3)]
        assert near.distance.tolist() == [pytest.approx(0, abs=0.01), pytest.approx(1.38, abs=0.01)]

    def test_far_north(self) -> None:
        # Degrees of longitude are half as long in Alaska, so a box in degrees must be twice as wide.
        path = make_path(np.array([[61.0, -150.0], [66.0, -150.0]]), 345)
        near = nearest_on_path(path, np.array([65.9]), np.array([-150.17]), 5)
        assert near.distance[0] == pytest.approx(miles_between((65.9, -150.17), (65.9, -150.0)), abs=0.03)


class TestSimplify:
    @pytest.mark.parametrize("seed", range(6))
    def test_no_point_strays_further_than_the_tolerance(self, seed: int) -> None:
        points = wandering_route(seed)
        fewer = simplify(points)
        assert len(fewer) < len(points) / 2
        assert (fewer[0] == points[0]).all()
        assert (fewer[-1] == points[-1]).all()
        line = Path(fewer[:, 0], fewer[:, 1], np.arange(len(fewer), dtype=float))
        strayed = nearest_on_path(line, points[:, 0], points[:, 1], 5.0).distance
        assert strayed.max() < TOLERANCE_MILES * 1.1  # the two measure distances slightly differently

    def test_small_and_strange_lines(self) -> None:
        two = np.array([[40.0, -80.0], [41.0, -80.0]])
        assert simplify(two).tolist() == two.tolist()
        there_and_back = np.array([[40.0, -80.0], [41.0, -80.0], [40.0, -80.0]])
        assert simplify(there_and_back).tolist() == there_and_back.tolist()
        assert len(simplify(np.tile([40.0, -80.0], (50, 1)))) == 2
        assert len(simplify(np.column_stack((np.linspace(40, 41, 500), np.full(500, -80.0))))) == 2


class TestCorridor:
    @staticmethod
    def moved(index: StationIndex, latitudes: list[float], at_exit: list[bool]) -> StationIndex:
        return StationIndex(
            index.version,
            index.opis_id,
            np.array(latitudes),
            index.longitude,
            index.price,
            np.array(at_exit),
            index.stations,
        )

    def test_limits_depend_on_how_precise_the_position_is(self) -> None:
        limits = (EXIT_LIMIT_MILES, EXIT_LIMIT_MILES, TOWN_LIMIT_MILES, TOWN_LIMIT_MILES)
        off_route = [limit + extra for limit, extra in zip(limits, (-0.05, 0.05, -0.05, 0.05), strict=True)]
        index = self.moved(
            index_of((100, "3"), (200, "3"), (300, "3"), (400, "3")),
            [40 + miles / 69.09 for miles in off_route],
            [True, True, False, False],
        )
        assert stations_along(straight_route(500), index).row.tolist() == [0, 2]

    def test_driving_order_not_file_order(self) -> None:
        index = index_of((400, "3.1"), (100, "3.2"), (250, "3.3"))
        there = stations_along(straight_route(500), index)
        assert there.row.tolist() == [1, 2, 0]
        assert there.price.tolist() == [3.2, 3.3, 3.1]
        route = straight_route(500)
        back = Route(500, 1, encode([(p[0], p[1]) for p in route.points[::-1]]), "test")
        assert stations_along(back, index).row.tolist() == [0, 2, 1]

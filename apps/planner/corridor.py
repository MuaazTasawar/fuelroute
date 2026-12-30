"""The stations a driver could use on a route."""

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from apps.routing.base import Route
from apps.stations.index import StationIndex

from .geometry import Floats, make_path, nearest_on_path

# How far a station's listed position may be from the route. Measured against real truck stops (data/README.md),
# 95% of exit positions are within 1.7 miles of the truth and 95% of town positions within 6.7. A wider limit for
# towns would mostly add stations that are not on the way at all.
EXIT_LIMIT_MILES = 2.0
TOWN_LIMIT_MILES = 5.0


@dataclass(frozen=True, slots=True)
class Corridor:
    """Stations near a route, in driving order. Position i in every array is the same station."""

    row: NDArray[np.intp]  # position in the station index
    mile: Floats
    off_route: Floats
    price: Floats


def stations_along(route: Route, index: StationIndex) -> Corridor:
    path = make_path(route.points, route.distance_miles)
    nearest = nearest_on_path(path, index.latitude, index.longitude, max(EXIT_LIMIT_MILES, TOWN_LIMIT_MILES))
    limit = np.where(index.at_exit, EXIT_LIMIT_MILES, TOWN_LIMIT_MILES)
    row = np.flatnonzero(nearest.distance <= limit)
    # The ID settles ties, so the same trip always gives the same answer.
    row = row[np.lexsort((index.opis_id[row], nearest.mile[row]))]
    return Corridor(row, nearest.mile[row], nearest.distance[row], index.price[row])

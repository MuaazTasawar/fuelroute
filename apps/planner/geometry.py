"""Where points lie along a route, and how far from it."""

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from apps.stations.locate import EARTH_RADIUS_MILES

type Floats = NDArray[np.float64]

MILES_PER_DEGREE = np.radians(1.0) * EARTH_RADIUS_MILES
# Routing services send a point every few metres in a bend and none for miles on a ferry. Even spacing makes the work
# predictable, and cuts a corner by an eighth of a mile at most, far less than the stations' positions are uncertain.
_SPACING_MILES = 0.25
_BLOCK = 128  # 32 miles


@dataclass(frozen=True, slots=True)
class Path:
    """A route as a line, with the miles driven at each point."""

    latitude: Floats
    longitude: Floats
    mile: Floats


@dataclass(frozen=True, slots=True)
class Nearest:
    """For each point asked about: miles to the route (infinite if beyond the limit) and miles driven there."""

    distance: Floats
    mile: Floats


def make_path(points: Floats, total_miles: float) -> Path:
    latitude, longitude = points[:, 0], points[:, 1]
    middle = np.radians((latitude[1:] + latitude[:-1]) / 2)
    steps = MILES_PER_DEGREE * np.hypot(np.diff(latitude), np.diff(longitude) * np.cos(middle))
    mile = np.concatenate(([0.0], np.cumsum(steps)))
    even = np.linspace(0.0, mile[-1], int(np.ceil(mile[-1] / _SPACING_MILES)) + 1 if mile[-1] > 0 else 2)
    # The service measured the real road, so its total is the one to use.
    scale = total_miles / mile[-1] if mile[-1] > 0 else 1.0
    return Path(np.interp(even, mile, latitude), np.interp(even, mile, longitude), even * scale)


def nearest_on_path(path: Path, latitude: Floats, longitude: Floats, limit_miles: float) -> Nearest:
    """The closest place on the route for each point within `limit_miles` of it.

    The route is handled in blocks, and each block only looks at the points near its own bounding box. Within a block
    the earth is treated as flat, which is accurate to a few metres at this size.
    """
    distance = np.full(len(latitude), np.inf)
    mile = np.zeros(len(latitude))
    margin_lat = limit_miles / MILES_PER_DEGREE

    for start in range(0, len(path.mile) - 1, _BLOCK):
        lat = path.latitude[start : start + _BLOCK + 1]
        lon = path.longitude[start : start + _BLOCK + 1]
        miles = path.mile[start : start + _BLOCK + 1]
        south, north, west, east = lat.min(), lat.max(), lon.min(), lon.max()
        # Degrees of longitude are shortest at the edge furthest from the equator.
        margin_lon = margin_lat / np.cos(np.radians(max(abs(south), abs(north)) + margin_lat))
        near = np.flatnonzero(
            (latitude >= south - margin_lat)
            & (latitude <= north + margin_lat)
            & (longitude >= west - margin_lon)
            & (longitude <= east + margin_lon)
        )
        if not len(near):
            continue

        # Miles east (x) and north (y) of the block's first point.
        scale = MILES_PER_DEGREE * np.cos(np.radians((south + north) / 2))
        x, y = (lon - lon[0]) * scale, (lat - lat[0]) * MILES_PER_DEGREE
        px = ((longitude[near] - lon[0]) * scale)[:, None]
        py = ((latitude[near] - lat[0]) * MILES_PER_DEGREE)[:, None]
        dx, dy = np.diff(x), np.diff(y)
        length_squared = dx * dx + dy * dy
        length_squared[length_squared == 0] = 1.0  # two equal points: any share of the way is the same place
        share = np.clip(((px - x[:-1]) * dx + (py - y[:-1]) * dy) / length_squared, 0.0, 1.0)
        away = np.hypot(px - (x[:-1] + share * dx), py - (y[:-1] + share * dy))

        best = away.argmin(axis=1)
        rows = np.arange(len(near))
        found = away[rows, best]
        closer = (found <= limit_miles) & (found < distance[near])
        target, segment = near[closer], best[closer]
        distance[target] = found[closer]
        mile[target] = miles[segment] + share[rows[closer], segment] * (miles[segment + 1] - miles[segment])
    return Nearest(distance, mile)

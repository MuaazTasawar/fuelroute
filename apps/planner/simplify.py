"""Fewer points for the same line, so that a map does not have to download 35,000 of them."""

import numpy as np

from .geometry import MILES_PER_DEGREE, Floats

# About 50 metres: invisible until one zooms in to single streets.
TOLERANCE_MILES = 0.03


def simplify(points: Floats, tolerance_miles: float = TOLERANCE_MILES) -> Floats:
    """Douglas-Peucker: no point left out is further than the tolerance from the line that remains.

    The usual version handles one stretch at a time. This one splits every stretch that needs it in the same pass,
    so a coast-to-coast route takes some 20 passes of array work instead of thousands of small steps.
    """
    if len(points) < 3:
        return points
    y = points[:, 0] * MILES_PER_DEGREE
    x = points[:, 1] * MILES_PER_DEGREE * np.cos(np.radians(points[:, 0].mean()))
    keep = np.zeros(len(points), dtype=bool)
    keep[[0, -1]] = True
    # The stretches still to be checked, by their first and last point
    first, last = np.array([0]), np.array([len(points) - 1])
    while len(first):
        size = last - first  # the points of each stretch, without its last one
        begins = np.concatenate(([0], np.cumsum(size)[:-1]))
        stretch = np.repeat(np.arange(len(first)), size)
        point = np.arange(len(stretch)) - begins[stretch] + first[stretch]

        dx, dy = x[last] - x[first], y[last] - y[first]
        length_squared = dx * dx + dy * dy
        length_squared[length_squared == 0] = 1.0
        px, py = x[point] - x[first][stretch], y[point] - y[first][stretch]
        share = np.clip((px * dx[stretch] + py * dy[stretch]) / length_squared[stretch], 0.0, 1.0)
        away = (px - share * dx[stretch]) ** 2 + (py - share * dy[stretch]) ** 2

        furthest = np.maximum.reduceat(away, begins)
        split = np.flatnonzero((away == furthest[stretch]) & (away > tolerance_miles**2))
        # Several points of one stretch can be equally far; one is enough.
        parent, one_each = np.unique(stretch[split], return_index=True)
        middle = point[split[one_each]]
        keep[middle] = True
        first, last = np.concatenate((first[parent], middle)), np.concatenate((middle, last[parent]))
        open_ = last - first > 1
        first, last = first[open_], last[open_]
    return points[keep]

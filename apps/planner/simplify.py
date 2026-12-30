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
    kept = np.array([0, len(points) - 1])
    while True:
        # The stretch each point is in, by the kept points around it
        stretch = np.repeat(np.arange(len(kept) - 1), np.diff(kept))
        first, last = kept[stretch], kept[stretch + 1]
        dx, dy = x[last] - x[first], y[last] - y[first]
        px, py = x[:-1] - x[first], y[:-1] - y[first]
        length_squared = dx * dx + dy * dy
        length_squared[length_squared == 0] = 1.0
        share = np.clip((px * dx + py * dy) / length_squared, 0.0, 1.0)
        away = np.hypot(px - share * dx, py - share * dy)

        furthest = np.maximum.reduceat(away, kept[:-1])
        split = np.flatnonzero((away == furthest[stretch]) & (away > tolerance_miles))
        if not len(split):
            return points[kept]
        # Several points of one stretch can be equally far; one is enough.
        _, one_each = np.unique(stretch[split], return_index=True)
        kept = np.union1d(kept, split[one_each])

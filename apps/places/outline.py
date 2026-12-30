"""Whether a point is in the USA: the 50 states and Washington DC, from the Census Bureau's 1:5,000,000 outline."""

import json
from functools import lru_cache

import numpy as np
from django.conf import settings
from numpy.typing import NDArray

type Edges = tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]


@lru_cache(maxsize=1)
def _edges() -> Edges:
    with (settings.BASE_DIR / "data" / "usa_outline.json").open(encoding="utf-8") as file:
        rings = [np.array(ring, dtype=np.float64) for ring in json.load(file)]
    lat1, lon1 = (np.concatenate([ring[:-1, axis] for ring in rings]) for axis in (0, 1))
    lat2, lon2 = (np.concatenate([ring[1:, axis] for ring in rings]) for axis in (0, 1))
    return lat1, lon1, lat2, lon2


def in_usa(latitude: float, longitude: float) -> bool:
    """Counts the borders crossed when walking east from the point: an odd number means it is inside."""
    lat1, lon1, lat2, lon2 = _edges()
    crossing = (lat1 > latitude) != (lat2 > latitude)
    lat1, lon1, lat2, lon2 = lat1[crossing], lon1[crossing], lat2[crossing], lon2[crossing]
    border = lon1 + (latitude - lat1) * (lon2 - lon1) / (lat2 - lat1)
    return bool(np.count_nonzero(border > longitude) % 2)

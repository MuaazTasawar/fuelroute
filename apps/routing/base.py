"""What every routing service returns, and how it can fail."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import cached_property

import numpy as np
from numpy.typing import NDArray

METERS_PER_MILE = 1609.344
# A start or finish further than this from any road was not meant as a place to drive to.
MAX_METERS_TO_ROAD = 10 * METERS_PER_MILE

type Point = tuple[float, float]


class ProviderFailed(Exception):
    """The service is down, slow, overloaded or answered nonsense. Another one may work."""


class NoRoute(Exception):
    """The service works, and says one cannot drive there."""


@dataclass(frozen=True)
class Route:
    distance_miles: float
    duration_seconds: float
    polyline: str  # Google's encoded format with 5 decimals, about 1 metre
    provider: str

    @cached_property
    def points(self) -> NDArray[np.float64]:
        """One row per point: latitude, longitude."""
        return decode_polyline(self.polyline)


class Provider(ABC):
    name: str

    @abstractmethod
    def fetch(self, start: Point, finish: Point) -> Route:
        """Makes exactly one call."""


def make_route(meters: float, seconds: float, polyline: str, provider: str) -> Route:
    """Checks what a service sent, so nothing later has to."""
    try:
        route = Route(float(meters) / METERS_PER_MILE, float(seconds), polyline, provider)
        points = route.points
    except (TypeError, ValueError, AttributeError) as exc:
        raise ProviderFailed(f"unusable route: {exc}") from exc
    if len(points) < 2 or not (np.isfinite(route.distance_miles) and route.distance_miles >= 0):
        raise ProviderFailed("unusable route")
    if np.abs(points[:, 0]).max() > 90 or np.abs(points[:, 1]).max() > 180:
        raise ProviderFailed("unusable route: points outside the world")
    return route


def decode_polyline(text: str) -> NDArray[np.float64]:
    """Decodes a whole route at once; a loop in Python takes far longer on a coast-to-coast route.

    Each number is a run of characters holding 5 bits each, lowest first. The last one of a run is below 32.
    """
    chunks = np.frombuffer(text.encode("ascii"), dtype=np.uint8).astype(np.int64) - 63
    if not len(chunks):
        return np.empty((0, 2))
    if chunks.min() < 0 or chunks.max() > 63 or chunks[-1] >= 32:
        raise ValueError("not an encoded polyline")
    ends = np.flatnonzero(chunks < 32)
    starts = np.concatenate(([0], ends[:-1] + 1))
    position = np.arange(len(chunks)) - np.repeat(starts, ends - starts + 1)
    if position.max() > 6 or len(ends) % 2:
        raise ValueError("not an encoded polyline")
    values = np.add.reduceat((chunks & 31) << (5 * position), starts)
    steps = np.where(values & 1, ~(values >> 1), values >> 1)
    points: NDArray[np.float64] = steps.reshape(-1, 2).cumsum(axis=0) / 1e5
    return points

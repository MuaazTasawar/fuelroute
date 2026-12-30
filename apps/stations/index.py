"""All located stations in memory, as arrays, so finding those near a route needs no database query.

Each process loads the stations once and checks at most once a minute for a newer import. If the database is down,
the stations already in memory stay in use.
"""

import logging
import threading
import time
from dataclasses import dataclass

import numpy as np
from django.db import DatabaseError, InterfaceError
from numpy.typing import NDArray

from .models import ImportRun, Station

logger = logging.getLogger(__name__)

CHECK_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class StationIndex:
    """Position i in every array is the same station."""

    version: int
    opis_id: NDArray[np.int64]
    latitude: NDArray[np.float64]
    longitude: NDArray[np.float64]
    price: NDArray[np.float64]
    at_exit: NDArray[np.bool_]  # placed at its exit, so more precisely than at its town
    stations: tuple[Station, ...]

    def __len__(self) -> int:
        return len(self.stations)


_lock = threading.Lock()
_index: StationIndex | None = None
_checked_at = 0.0


def _latest_version() -> int:
    return ImportRun.objects.values_list("id", flat=True).first() or 0


def _load(version: int) -> StationIndex:
    stations = tuple(Station.objects.filter(latitude__isnull=False))
    arrays = (
        np.array([s.opis_id for s in stations], dtype=np.int64),
        np.array([s.latitude for s in stations], dtype=np.float64),
        np.array([s.longitude for s in stations], dtype=np.float64),
        np.array([float(s.price) for s in stations], dtype=np.float64),
        np.array([s.precision == Station.Precision.EXIT for s in stations], dtype=np.bool_),
    )
    for array in arrays:
        array.setflags(write=False)  # shared by every thread
    logger.info("Loaded %d stations from import %d", len(stations), version)
    return StationIndex(version, *arrays, stations)


def get_index() -> StationIndex:
    global _index, _checked_at
    current = _index
    if current is not None and time.monotonic() - _checked_at < CHECK_SECONDS:
        return current
    with _lock:
        if _index is not None and time.monotonic() - _checked_at < CHECK_SECONDS:
            return _index
        try:
            # The version is read first: an import finishing in between only causes one extra reload.
            version = _latest_version()
            if _index is None or _index.version != version:
                _index = _load(version)
        except (DatabaseError, InterfaceError):
            if _index is None:
                raise
            logger.warning("Could not check for new stations; keeping import %d", _index.version, exc_info=True)
        _checked_at = time.monotonic()
        return _index


def reset() -> None:
    """Forget everything (used by tests)."""
    global _index, _checked_at
    with _lock:
        _index, _checked_at = None, 0.0

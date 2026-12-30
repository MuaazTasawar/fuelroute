"""The shared cache, for everything that can live without it.

A dead Redis costs a timeout on every use, and one request uses it several times. So after a failure it is left alone
for a few seconds, and every use in that time answers at once as if nothing were stored.
"""

import logging
import threading
import time
from typing import Any

from django.core.cache import cache

logger = logging.getLogger(__name__)

PAUSE_SECONDS = 5.0

_lock = threading.Lock()
_paused_until = 0.0


def is_paused() -> bool:
    return time.monotonic() < _paused_until


def failed() -> None:
    """Call from an `except` block."""
    global _paused_until
    with _lock:
        already = is_paused()
        _paused_until = time.monotonic() + PAUSE_SECONDS
    if not already:
        logger.warning("The cache is unavailable; doing without it for %.0f s", PAUSE_SECONDS, exc_info=True)


def get(key: str) -> Any:
    """None if there is no such value, or no working cache."""
    if is_paused():
        return None
    try:
        return cache.get(key)
    except Exception:
        failed()
        return None


def put(key: str, value: Any, seconds: int) -> None:
    if is_paused():
        return
    try:
        cache.set(key, value, seconds)
    except Exception:
        failed()


def count(key: str, seconds: int) -> int:
    """How often this was called with the key, itself included. 0 without a working cache."""
    if is_paused():
        return 0
    try:
        cache.add(key, 0, seconds)
        return int(cache.incr(key))
    except ValueError:
        return 1  # it expired between the two calls
    except Exception:
        failed()
        return 0


def reset() -> None:
    """Used by tests."""
    global _paused_until
    with _lock:
        _paused_until = 0.0

"""Keeps calls to a service at least a given time apart, across every process and server that shares Redis.

Without Redis each process keeps its own pace. That is less strict, but the API stays up.
"""

import logging
import threading
import time
from collections import defaultdict

import redis
from django.conf import settings

logger = logging.getLogger(__name__)

# Books the next free moment and returns how long to wait for it, or -1 if that is too long. Uses Redis's clock,
# so servers whose clocks differ still agree.
_BOOK = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local free = math.max(now, tonumber(redis.call('GET', KEYS[1]) or 0))
local wait = free - now
if wait > tonumber(ARGV[2]) then return -1 end
redis.call('SET', KEYS[1], string.format('%.0f', free + ARGV[1]), 'PX', wait + ARGV[1])
return wait
"""


class TooBusy(Exception):
    """The next free moment is too far away."""


_lock = threading.Lock()
_free: dict[str, float] = defaultdict(float)
_client = (
    redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=0.5, socket_timeout=0.5)
    if settings.REDIS_URL
    else None
)
_book = _client.register_script(_BOOK) if _client else None


def _book_locally(name: str, interval: float, max_wait: float) -> float:
    with _lock:
        now = time.monotonic()
        free = max(now, _free[name])
        if free - now > max_wait:
            return -1
        _free[name] = free + interval
        return free - now


def wait_for_turn(name: str, interval: float, max_wait: float) -> None:
    if interval <= 0:
        return
    wait = None
    if _book is not None:
        try:
            millis = int(_book(keys=[f"fuelroute:turn:{name}"], args=[int(interval * 1000), int(max_wait * 1000)]))
            wait = millis / 1000 if millis >= 0 else -1
        except redis.RedisError:
            logger.warning("Redis is unavailable; limiting calls per process", exc_info=True)
    if wait is None:
        wait = _book_locally(name, interval, max_wait)
    if wait < 0:
        raise TooBusy
    if wait > 0:
        time.sleep(wait)


def reset() -> None:
    """Forget the local bookings and close idle connections (used by tests)."""
    with _lock:
        _free.clear()
    if _client is not None:
        _client.connection_pool.disconnect()

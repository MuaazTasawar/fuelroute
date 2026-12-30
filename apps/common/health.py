"""Health probes.

/api/v1/health/live/   The process is up. Touches nothing else, so a slow dependency cannot get it restarted.
/api/v1/health/ready/  This instance can serve traffic. A dead database fails it. A dead cache is reported but
                       does not, because the API still works without one, only slower.

Results are reused for two seconds, so the endpoint cannot be used to hammer the database.
"""

import logging
import threading
import time

from django.core.cache import cache
from django.db import connection
from django.http import HttpRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

logger = logging.getLogger(__name__)

RESULT_TTL_SECONDS = 2.0

_lock = threading.Lock()
_last: tuple[float, dict[str, bool]] | None = None


def _database_works() -> bool:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        return True
    except Exception:
        logger.warning("Health: the database check failed", exc_info=True)
        return False


def _cache_works() -> bool:
    try:
        cache.set("health", "ok", 10)
        return bool(cache.get("health") == "ok")
    except Exception:
        logger.warning("Health: the cache check failed", exc_info=True)
        return False


def _check() -> dict[str, bool]:
    global _last
    with _lock:
        now = time.monotonic()
        if _last is None or now - _last[0] >= RESULT_TTL_SECONDS:
            _last = (now, {"database": _database_works(), "cache": _cache_works()})
        return _last[1]


def reset() -> None:
    """Forget the stored result (used by tests)."""
    global _last
    with _lock:
        _last = None


@require_safe
@never_cache
def live(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"status": "ok"})


@require_safe
@never_cache
def ready(request: HttpRequest) -> JsonResponse:
    result = _check()
    if not result["database"]:
        state, code = "unavailable", 503
    else:
        state, code = ("ok" if result["cache"] else "degraded"), 200
    checks = {name: "ok" if works else "failed" for name, works in result.items()}
    return JsonResponse({"status": state, "checks": checks}, status=code)

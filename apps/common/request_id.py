"""One id per request, on the response and on every log line, plus one summary line per request."""

import logging
import re
import time
import uuid
from collections.abc import Callable
from contextvars import ContextVar

from django.http import HttpRequest
from django.http.response import HttpResponseBase

HEADER = "X-Request-ID"
_VALID = re.compile(r"[A-Za-z0-9-]{8,64}")
_current: ContextVar[str] = ContextVar("request_id", default="-")

logger = logging.getLogger("fuelroute.access")


def current() -> str:
    return _current.get()


class RequestIDMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponseBase]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponseBase:
        # The value is written to the logs, so anything unusual from a client is replaced.
        sent = request.headers.get(HEADER, "")
        request_id = sent if _VALID.fullmatch(sent) else uuid.uuid4().hex
        token = _current.set(request_id)
        started = time.perf_counter()
        try:
            response = self.get_response(request)
            response[HEADER] = request_id
            # Health probes arrive every few seconds and would bury everything else. The query string is left
            # out because it can hold the places a person travels between.
            level = logging.DEBUG if request.path.startswith("/api/v1/health/") else logging.INFO
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.log(
                level, "%s %s %s %.1fms", request.method, request.path, response.status_code, elapsed_ms
            )
            return response
        finally:
            _current.reset(token)

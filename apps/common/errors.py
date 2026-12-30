"""One error format for the whole API:

    {"error": {"code": "...", "message": "...", "details": ..., "request_id": "..."}}

`details` appears only for invalid input and rate limits. `request_id` matches the server log, so a problem
can be reported without the response ever showing a traceback, a host name or SQL.
"""

import logging
from typing import Any

from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.db import InterfaceError, OperationalError
from django.http import Http404, HttpRequest, JsonResponse
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from . import request_id

logger = logging.getLogger(__name__)

RETRY_AFTER_SECONDS = "5"


class Problem(exceptions.APIException):
    """A failure with a code that clients can rely on and a message written for people."""

    def __init__(self, status_code: int, code: str, message: str, details: Any = None, retry_after: int = 0) -> None:
        super().__init__(message, code)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        self.retry_after = retry_after


def envelope(code: str, message: str, details: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    error["request_id"] = request_id.current()
    return {"error": error}


def exception_handler(exc: Exception, context: dict[str, Any]) -> Response:
    """Turns every exception raised in an API view into the format above."""
    if isinstance(exc, (OperationalError, InterfaceError)):
        logger.error("Database unavailable", exc_info=exc)
        return Response(
            envelope("unavailable", "The service is temporarily unavailable. Please retry shortly."),
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
            headers={"Retry-After": RETRY_AFTER_SECONDS},
        )

    if isinstance(exc, RequestDataTooBig):
        return Response(
            envelope("request_too_large", f"The request body may hold {settings.DATA_UPLOAD_MAX_MEMORY_SIZE} bytes."),
            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        )

    response = drf_exception_handler(exc, context)
    if response is None:
        logger.error("Unhandled exception", exc_info=exc)
        return Response(
            envelope("server_error", "Something went wrong on our side."),
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    details = None
    if isinstance(exc, Problem):
        code, message, details = exc.code, exc.message, exc.details
        if exc.retry_after:
            response["Retry-After"] = str(exc.retry_after)
    elif isinstance(exc, exceptions.ValidationError):
        code, message, details = "invalid_input", "The request data is invalid.", response.data
    elif isinstance(exc, exceptions.ParseError):
        # The parser's own message can repeat what the client sent.
        code, message = "malformed_request", "The request body is not valid JSON."
    elif isinstance(exc, exceptions.Throttled):
        code, message = "rate_limited", "Too many requests. Please slow down."
        wait: float | None = getattr(exc, "wait", None)  # set by DRF, missing from its type stubs
        details = {"retry_after_seconds": int(wait)} if wait is not None else None
    elif isinstance(exc, Http404):
        # Django's message can name models.
        code, message = "not_found", "Not found."
    elif isinstance(exc, exceptions.APIException):
        codes = exc.get_codes()
        code = codes if isinstance(codes, str) else "error"
        message = str(exc.detail)
    else:
        code, message = "permission_denied", "You do not have permission to do this."
    response.data = envelope(code, message, details)
    return response


# Errors raised outside API views, such as an unknown address, which Django would answer with HTML.


def bad_request(request: HttpRequest, exception: Exception) -> JsonResponse:
    return JsonResponse(envelope("bad_request", "The request could not be processed."), status=400)


def permission_denied(request: HttpRequest, exception: Exception) -> JsonResponse:
    return JsonResponse(envelope("permission_denied", "You do not have permission to do this."), status=403)


def not_found(request: HttpRequest, exception: Exception) -> JsonResponse:
    return JsonResponse(envelope("not_found", "Not found."), status=404)


def server_error(request: HttpRequest) -> JsonResponse:
    return JsonResponse(envelope("server_error", "Something went wrong on our side."), status=500)

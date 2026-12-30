"""What one client may ask for, and how much of the server may wait for others."""

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from ipaddress import ip_address, ip_network
from typing import IO, Any

from django.conf import settings
from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser
from rest_framework.request import Request
from rest_framework.throttling import BaseThrottle
from rest_framework.views import APIView

from . import store
from .errors import Problem

WINDOW_SECONDS = 60

# Of the 16 threads in each process, this many may wait for outside services. The rest keep answering known trips
# and health checks, however slow those services are.
MAX_WAITING_OUTSIDE = 12
_outside = threading.BoundedSemaphore(MAX_WAITING_OUTSIDE)


@contextmanager
def outside_call() -> Iterator[None]:
    """Wrap whatever waits for an outside service."""
    if not _outside.acquire(blocking=False):
        raise Problem(503, "busy", "Too many new routes at once. Please retry shortly.", retry_after=5)
    try:
        yield
    finally:
        _outside.release()


class SafeJSONParser(JSONParser):
    """Python's JSON reader gives up on thousands of nested brackets with an error REST framework does not expect."""

    def parse(self, stream: IO[Any], media_type: str | None = None, parser_context: Any = None) -> Any:
        try:
            return super().parse(stream, media_type, parser_context)
        except RecursionError:
            raise ParseError from None


class ClientThrottle(BaseThrottle):
    """Requests per client and minute. Without a working cache nobody is limited: being up matters more."""

    def allow_request(self, request: Request, view: APIView) -> bool:
        allowed = settings.CLIENT_REQUESTS_PER_MINUTE
        if allowed <= 0:
            return True
        window = int(time.time() // WINDOW_SECONDS)
        used = store.count(f"client:{window}:{client_of(self.get_ident(request))}", WINDOW_SECONDS)
        return bool(used <= allowed)

    def wait(self) -> float:
        return WINDOW_SECONDS - time.time() % WINDOW_SECONDS + 1


def client_of(address: str | None) -> str:
    """A home or a server usually has a whole /64 of IPv6 addresses, so those count as one client."""
    try:
        ip = ip_address((address or "").strip())
    except ValueError:
        return "unknown"
    if ip.version == 4:
        return str(ip)
    if ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    return str(ip_network((ip, 64), strict=False).network_address)

import os
from collections.abc import Callable, Iterator

import httpx
import pytest
from django.conf import settings
from django.core.cache import cache
from django.db import connection

from apps.common import health, http, store
from apps.routing import limiter, service
from apps.stations import index


def pytest_sessionstart(session: pytest.Session) -> None:
    """In Docker and CI the suite must really use PostgreSQL and Redis, not quietly fall back."""
    if os.environ.get("REQUIRE_SERVICES") == "1":
        if connection.vendor != "postgresql":
            pytest.exit("REQUIRE_SERVICES is set, but the tests are not using PostgreSQL", returncode=1)
        if "redis" not in settings.CACHES["default"]["BACKEND"]:
            pytest.exit("REQUIRE_SERVICES is set, but the tests are not using Redis", returncode=1)


def _reset() -> None:
    health.reset()
    index.reset()
    limiter.reset()
    store.reset()
    service.health.reset()


@pytest.fixture(autouse=True)
def _clean_state() -> Iterator[None]:
    cache.clear()
    _reset()
    yield
    _reset()


class Outside:
    """Stands in for every outside service and records what was sent. A call with no answer prepared is an error."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answers: dict[str, Callable[[httpx.Request], httpx.Response]] = {}

    def answer(self, host: str, answer: Callable[[httpx.Request], httpx.Response]) -> None:
        self.answers[host] = answer

    def answer_json(self, host: str, body: object, status: int = 200) -> None:
        self.answer(host, lambda request: httpx.Response(status, json=body))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host not in self.answers:
            raise AssertionError(f"unexpected call to {request.url.host}")
        return self.answers[request.url.host](request)


@pytest.fixture(autouse=True)
def outside(monkeypatch: pytest.MonkeyPatch) -> Outside:
    """Tests never reach the internet."""
    fake = Outside()
    monkeypatch.setattr(http.client, "_transport", httpx.MockTransport(fake.handle))
    monkeypatch.setattr(http.client, "_mounts", {})
    return fake

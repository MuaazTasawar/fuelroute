import os
from collections.abc import Iterator

import pytest
from django.conf import settings
from django.core.cache import cache
from django.db import connection

from apps.common import health
from apps.stations import index


def pytest_sessionstart(session: pytest.Session) -> None:
    """In Docker and CI the suite must really use PostgreSQL and Redis, not quietly fall back."""
    if os.environ.get("REQUIRE_SERVICES") == "1":
        if connection.vendor != "postgresql":
            pytest.exit("REQUIRE_SERVICES is set, but the tests are not using PostgreSQL", returncode=1)
        if "redis" not in settings.CACHES["default"]["BACKEND"]:
            pytest.exit("REQUIRE_SERVICES is set, but the tests are not using Redis", returncode=1)


@pytest.fixture(autouse=True)
def _clean_state() -> Iterator[None]:
    cache.clear()
    health.reset()
    index.reset()
    yield
    health.reset()
    index.reset()

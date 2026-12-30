"""Street addresses, from the Census Bureau's free geocoder. No key is needed."""

import hashlib
import logging
from dataclasses import dataclass

import httpx
from django.core.cache import cache

from apps.common.errors import Problem
from apps.common.http import client

logger = logging.getLogger(__name__)

URL = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
CACHE_SECONDS = 7 * 24 * 3600


@dataclass(frozen=True, slots=True)
class Address:
    label: str
    state: str
    latitude: float
    longitude: float


def _cache_key(text: str) -> str:
    # Hashed: an address can be someone's home, and cache keys show up in logs and tools.
    return "address:" + hashlib.sha256(text.lower().encode()).hexdigest()


def find_address(text: str) -> tuple[Address | None, int]:
    """The best match, or None if there is none, and the number of calls made."""
    key = _cache_key(text)
    try:
        if (known := cache.get(key)) is not None:
            return (Address(*known) if known else None), 0
    except Exception:
        logger.warning("The cache is unavailable", exc_info=True)

    found = _ask(text)
    try:
        value = (found.label, found.state, found.latitude, found.longitude) if found else ()
        cache.set(key, value, CACHE_SECONDS)
    except Exception:
        logger.warning("The cache is unavailable", exc_info=True)
    return found, 1


def _ask(text: str) -> Address | None:
    try:
        response = client.get(URL, params={"address": text, "benchmark": "Public_AR_Current", "format": "json"})
        response.raise_for_status()
        matches = response.json()["result"]["addressMatches"]
        if not matches:
            return None
        best = matches[0]
        return Address(
            label=str(best["matchedAddress"]),
            state=str(best["addressComponents"]["state"]),
            latitude=float(best["coordinates"]["y"]),
            longitude=float(best["coordinates"]["x"]),
        )
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
        # Only the kind of error: the full message holds the address.
        logger.warning("The address service failed: %s", type(exc).__name__)
        raise Problem(
            503,
            "address_service_unavailable",
            'Street addresses cannot be looked up right now. "City, ST" and coordinates still work.',
        ) from None

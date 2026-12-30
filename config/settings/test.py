"""Tests. SQLite and an in-memory cache by default; PostgreSQL and Redis in Docker and CI."""

from .base import *

SECRET_KEY = "tests-only"  # noqa: S105  # nosec B105
ADMIN_ENABLED = True
CLIENT_REQUESTS_PER_MINUTE = 0  # every test comes from the same address
ALLOWED_HOSTS = ["testserver"]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

DATABASES = {"default": env.db_url("DATABASE_URL", default="sqlite:///:memory:")}

CACHES = {
    "default": redis_cache(REDIS_URL) if REDIS_URL else {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
}
# No collected files exist while testing, and WhiteNoise warns about the missing folder.
MIDDLEWARE = [m for m in MIDDLEWARE if "whitenoise" not in m]

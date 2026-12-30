"""Local development, on the host or in docker-compose.yml. Never used on a server."""

from .base import *

ADMIN_ENABLED = True
DEBUG = env.bool("DJANGO_DEBUG", default=True)
SECRET_KEY = "local-development-only"  # noqa: S105  # nosec B105
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]

DATABASES = {"default": env.db_url("DATABASE_URL", default=f"sqlite:///{(BASE_DIR / 'dev.sqlite3').as_posix()}")}

CACHES = {
    "default": redis_cache(REDIS_URL) if REDIS_URL else {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
}

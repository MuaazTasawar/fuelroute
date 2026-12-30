"""Settings shared by every environment. Secrets and addresses come from environment variables."""

from pathlib import Path
from typing import Any

import environ
from django.utils.csp import CSP

BASE_DIR = Path(__file__).resolve().parent.parent.parent
env = environ.Env()

DEBUG = False
APPEND_SLASH = True

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "drf_spectacular_sidecar",
    "apps.common",
    "apps.stations",
    "apps.places",
    "apps.routing",
    "apps.planner",
    "apps.api",
    "apps.web",
]

MIDDLEWARE = [
    "apps.common.request_id.RequestIDMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{name}"}
    for name in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"


def redis_cache(url: str) -> dict[str, Any]:
    """The cache only makes answers faster, so a dead Redis must cost a request a moment, not a long wait."""
    return {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": url,
        "KEY_PREFIX": "fuelroute",
        "OPTIONS": {"socket_connect_timeout": 0.5, "socket_timeout": 0.5},
    }


# Empty means no Redis: an in-memory cache, and a rate limit per process.
REDIS_URL = env.str("REDIS_URL", default="")

# Outside services. Their operators ask callers to identify the application.
OUTGOING_USER_AGENT = env.str("OUTGOING_USER_AGENT", default="fuelroute/1.0")
ROUTING_OSRM_URL = env.str("ROUTING_OSRM_URL", default="https://router.project-osrm.org").rstrip("/")
# Seconds between calls. The public server allows one per second; use 0 for a server of your own.
ROUTING_OSRM_INTERVAL = env.float("ROUTING_OSRM_INTERVAL", default=1.0)
ROUTING_ORS_URL = env.str("ROUTING_ORS_URL", default="https://api.heigit.org/openrouteservice").rstrip("/")
ORS_API_KEY = env.str("ORS_API_KEY", default="")

# The truck of the brief. A tank holds range / miles per gallon = 50 gallons.
VEHICLE_RANGE_MILES = env.float("VEHICLE_RANGE_MILES", default=500.0)
VEHICLE_MILES_PER_GALLON = env.float("VEHICLE_MILES_PER_GALLON", default=10.0)
# Dollars a stop must save to be worth making. 0 gives the lowest fuel cost, with about twice as many stops.
FUEL_STOP_COST = env.float("FUEL_STOP_COST", default=5.0)

# The admin site is a login page open to everyone, so a server has to ask for it.
ADMIN_ENABLED = env.bool("ADMIN_ENABLED", default=False)

# Pages load nothing from other sites. The map and the documentation allow what they need where they are defined.
SECURE_CSP = {
    "default-src": [CSP.SELF],
    "img-src": [CSP.SELF, "data:"],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.NONE],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Fuelroute API",
    "DESCRIPTION": "Driving routes in the USA with the cheapest places to buy fuel on the way.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    # Served from here rather than from a CDN.
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
}

# Refused before the body is read. Far more than two addresses need.
DATA_UPLOAD_MAX_MEMORY_SIZE = 16 * 1024

# Requests per minute from one address to the route endpoint. 0 means no limit.
CLIENT_REQUESTS_PER_MINUTE = env.int("CLIENT_REQUESTS_PER_MINUTE", default=60)

REST_FRAMEWORK = {
    # Proxies in front of the API. With 0 the X-Forwarded-For header is ignored, because a client can write anything
    # into it.
    "NUM_PROXIES": env.int("PROXY_COUNT", default=0),
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    # A public API with no user accounts. The admin signs in through Django itself.
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "apps.common.errors.exception_handler",
    "UNAUTHENTICATED_USER": None,
}

LOGGING: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "request_id": {"()": "apps.common.logs.RequestIDFilter"},
        "not_busy": {"()": "apps.common.logs.NotBusyFilter"},
    },
    "formatters": {
        "json": {"()": "apps.common.logs.JSONFormatter"},
        "text": {"format": "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "filters": ["request_id"],
            "formatter": env.str("LOG_FORMAT", default="text"),
        }
    },
    "root": {"handlers": ["console"], "level": env.str("LOG_LEVEL", default="INFO")},
    # Replaces Django's own handlers (stderr, and email to admins), so each line is written once.
    "loggers": {
        "django": {"handlers": [], "level": "INFO", "propagate": True},
        # Repeats what the access log says about every refused request.
        "django.request": {"level": "ERROR", "filters": ["not_busy"]},
        # Scanners try wrong host names all day, and each one would log a traceback. The access log has the 400.
        "django.security.DisallowedHost": {"handlers": [], "level": "CRITICAL", "propagate": False},
        # At INFO it writes every address it calls, and those contain people's street addresses.
        "httpx": {"level": "WARNING"},
    },
}

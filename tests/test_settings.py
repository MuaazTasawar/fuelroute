"""Production settings, loaded in a separate process the way a server loads them."""

import os
import subprocess
import sys

import pytest

from config.settings import base

GOOD = {
    "DJANGO_SECRET_KEY": "k9" * 30,
    "DJANGO_ALLOWED_HOSTS": "api.example.com",
    "DATABASE_URL": "postgres://u:p@db/fuelroute",
    "REDIS_URL": "redis://cache:6379/0",
}


def load(code: str = "", **changes: str | None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in GOOD}
    env |= {k: v for k, v in (GOOD | changes).items() if v is not None}
    script = f"import config.settings.prod as s\n{code}"
    return subprocess.run(  # noqa: S603
        [sys.executable, "-c", script], env=env, cwd=base.BASE_DIR, capture_output=True, text=True, timeout=60
    )


def test_good_values_load_with_safe_defaults() -> None:
    result = load(
        "assert s.DEBUG is False\n"
        "assert s.SECURE_SSL_REDIRECT and s.SESSION_COOKIE_SECURE and s.CSRF_COOKIE_SECURE\n"
        "assert s.SECURE_HSTS_SECONDS >= 31536000\n"
        "assert s.DATABASES['default']['OPTIONS']['connect_timeout'] == 3\n"
        "assert s.ALLOWED_HOSTS == ['api.example.com']\n"
        "assert s.LOGGING['handlers']['console']['formatter'] == 'json'\n"
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name", list(GOOD))
def test_every_required_value_is_required(name: str) -> None:
    result = load(**{name: None})
    assert result.returncode != 0
    assert name in result.stderr


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DJANGO_SECRET_KEY", "short"),
        ("DJANGO_SECRET_KEY", "change-me-" + "x" * 60),
        ("DJANGO_ALLOWED_HOSTS", "*"),
        ("DJANGO_ALLOWED_HOSTS", ""),
    ],
)
def test_weak_values_stop_startup(name: str, value: str) -> None:
    result = load(**{name: value})
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr
    assert name in result.stderr


def test_production_app_answers_requests() -> None:
    """Through the real WSGI entry point: HTTPS is enforced, except for the container's own health check."""
    result = load(
        "import os\n"
        "os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings.prod'\n"
        "import config.wsgi\n"
        "from django.test import Client\n"
        "client = Client(raise_request_exception=False)\n"
        "live = '/api/v1/health/live/'\n"
        "https = {'X-Forwarded-Proto': 'https'}\n"
        "host = 'api.example.com'\n"
        "assert client.get(live, SERVER_NAME=host).status_code == 200\n"
        "plain = client.get('/x/', SERVER_NAME=host)\n"
        "assert (plain.status_code, plain['Location']) == (301, 'https://api.example.com/x/')\n"
        "secure = client.get('/x/', SERVER_NAME=host, headers=https)\n"
        "assert secure.status_code == 404\n"
        "assert secure.json()['error']['code'] == 'not_found'\n"
        "assert 'max-age=31536000' in secure['Strict-Transport-Security']\n"
        "assert client.get('/admin/', SERVER_NAME=host, headers=https).status_code == 404\n"
        "from django.conf import settings\n"
        "assert settings.REST_FRAMEWORK['NUM_PROXIES'] == 1\n"
        "from apps.common.limits import ClientThrottle\n"
        "from django.test import RequestFactory\n"
        "sent = RequestFactory().get('/', headers={'X-Forwarded-For': 'made-up, 203.0.113.9'})\n"
        "assert ClientThrottle().get_ident(sent) == '203.0.113.9'\n"
        "wrong = client.get(live, SERVER_NAME='evil.example')\n"
        "assert wrong.status_code == 400\n"
        "assert wrong.json()['error']['code'] == 'bad_request'\n"
    )
    assert result.returncode == 0, result.stderr
    assert "DisallowedHost" not in result.stderr  # scanners would fill the log

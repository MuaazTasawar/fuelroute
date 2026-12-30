import json
import logging

import pytest
from django.db import OperationalError
from django.http import Http404
from django.test import Client, RequestFactory
from rest_framework import exceptions

from apps.common import errors, health, logs, request_id

LIVE = "/api/v1/health/live/"
READY = "/api/v1/health/ready/"


class TestProbes:
    def test_live_needs_no_database(self, client: Client) -> None:
        # No django_db mark: any query would fail this test.
        response = client.get(LIVE)
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert "no-store" in response["Cache-Control"]

    @pytest.mark.django_db
    def test_ready_when_everything_works(self, client: Client) -> None:
        response = client.get(READY)
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "checks": {"database": "ok", "cache": "ok"}}

    def test_dead_database_fails_readiness(self, client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken() -> None:
            raise OperationalError("could not connect to host db.internal")

        monkeypatch.setattr(health.connection, "cursor", broken)
        response = client.get(READY)
        assert response.status_code == 503
        assert response.json()["checks"]["database"] == "failed"
        assert b"db.internal" not in response.content

    @pytest.mark.django_db
    def test_dead_cache_only_degrades(self, client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken(*args: object) -> None:
            raise ConnectionError

        monkeypatch.setattr(health.cache, "set", broken)
        response = client.get(READY)
        assert response.status_code == 200
        assert response.json() == {"status": "degraded", "checks": {"database": "ok", "cache": "failed"}}

    def test_result_is_reused_then_refreshed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[int] = []
        clock = [100.0]
        monkeypatch.setattr(health, "_database_works", lambda: calls.append(1) is None)
        monkeypatch.setattr(health, "_cache_works", lambda: True)
        monkeypatch.setattr(health.time, "monotonic", lambda: clock[0])
        health._check()
        clock[0] += health.RESULT_TTL_SECONDS - 0.1
        health._check()
        assert len(calls) == 1
        clock[0] += 0.2
        health._check()
        assert len(calls) == 2

    def test_only_reads_are_allowed(self, client: Client) -> None:
        assert client.post(LIVE).status_code == 405


class TestRequestID:
    def test_created_when_missing(self, client: Client) -> None:
        first, second = client.get(LIVE)[request_id.HEADER], client.get(LIVE)[request_id.HEADER]
        assert len(first) == 32
        assert first != second

    def test_valid_id_is_kept(self, client: Client) -> None:
        response = client.get(LIVE, headers={request_id.HEADER: "abc-12345"})
        assert response[request_id.HEADER] == "abc-12345"

    @pytest.mark.parametrize("bad", ["short", "x" * 65, "has spaces in it", "forged\nline-here"])
    def test_unusual_id_is_replaced(self, client: Client, bad: str) -> None:
        assert client.get(LIVE, headers={request_id.HEADER: bad})[request_id.HEADER] != bad

    def test_does_not_leak_out_of_the_request(self, client: Client) -> None:
        client.get(LIVE)
        assert request_id.current() == "-"

    def test_access_log_has_no_query_string(self, client: Client, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.INFO, "fuelroute.access"):
            client.get("/missing/?start=Home")
        lines = [r.getMessage() for r in caplog.records if r.name == "fuelroute.access"]
        assert len(lines) == 1
        assert lines[0].startswith("GET /missing/ 404 ")
        assert "Home" not in lines[0]


class TestJSONLogs:
    def test_one_line_even_with_line_breaks_and_a_traceback(self) -> None:
        try:
            raise ValueError("boom")
        except ValueError as exc:
            info = (type(exc), exc, exc.__traceback__)
        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "a\nb %s", ("c",), info)
        logs.RequestIDFilter().filter(record)
        text = logs.JSONFormatter().format(record)
        assert "\n" not in text
        entry = json.loads(text)
        assert entry["message"] == "a\nb c"
        assert entry["request_id"] == "-"
        assert "ValueError: boom" in entry["exception"]


class TestErrors:
    @pytest.mark.parametrize(
        ("exc", "status", "code"),
        [
            (exceptions.ValidationError({"start": ["Required."]}), 400, "invalid_input"),
            (exceptions.ParseError("secret text"), 400, "malformed_request"),
            (exceptions.Throttled(wait=3), 429, "rate_limited"),
            (exceptions.Throttled(), 429, "rate_limited"),
            (exceptions.MethodNotAllowed("PUT"), 405, "method_not_allowed"),
            (exceptions.PermissionDenied(), 403, "permission_denied"),
            (errors.exceptions.NotFound(), 404, "not_found"),
            (Http404("No Station matches the given query."), 404, "not_found"),
            (OperationalError("host db.internal"), 503, "unavailable"),
            (RuntimeError("secret text"), 500, "server_error"),
        ],
    )
    def test_format(self, exc: Exception, status: int, code: str) -> None:
        response = errors.exception_handler(exc, {})
        assert response.status_code == status
        assert set(response.data) == {"error"}
        assert response.data["error"]["code"] == code
        assert response.data["error"]["request_id"]
        text = json.dumps(response.data)
        for leaked in ("secret text", "db.internal", "Station matches"):
            assert leaked not in text

    def test_details(self) -> None:
        invalid = errors.exception_handler(exceptions.ValidationError({"start": ["Required."]}), {})
        assert invalid.data["error"]["details"] == {"start": ["Required."]}
        limited = errors.exception_handler(exceptions.Throttled(wait=3), {})
        assert limited.data["error"]["details"]["retry_after_seconds"] >= 3
        assert "details" not in errors.exception_handler(exceptions.Throttled(), {}).data["error"]

    def test_django_permission_error(self) -> None:
        from django.core.exceptions import PermissionDenied

        assert (
            errors.exception_handler(PermissionDenied("why"), {}).data["error"]["code"] == "permission_denied"
        )

    def test_unknown_address_is_json(self, client: Client) -> None:
        response = client.get("/nope/")
        assert response.status_code == 404
        body = response.json()["error"]
        assert body["code"] == "not_found"
        assert body["request_id"] == response[request_id.HEADER]

    def test_other_django_errors_are_json(self, rf: RequestFactory) -> None:
        request = rf.get("/")
        assert errors.bad_request(request, Exception()).status_code == 400
        assert errors.permission_denied(request, Exception()).status_code == 403
        assert errors.server_error(request).status_code == 500

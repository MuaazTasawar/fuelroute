"""The map page and the API documentation."""

import re

import pytest
from django.contrib.staticfiles import finders
from django.http import HttpResponse
from django.test import Client


def policy(response: HttpResponse) -> str:
    return response["Content-Security-Policy"]


class TestMapPage:
    def test_page(self, client: Client) -> None:
        response = client.get("/")
        assert response.status_code == 200
        assert 'data-api="/api/v1/routes/"' in response.content.decode()

    def test_files_it_loads_exist(self, client: Client) -> None:
        files = re.findall(r'(?:src|href)="/static/([^"]+)"', client.get("/").content.decode())
        assert len(files) == 5
        for file in files:
            assert finders.find(file), file

    def test_only_allows_what_it_needs(self, client: Client) -> None:
        response = client.get("/")
        assert "default-src 'self'" in policy(response)
        assert "img-src 'self' data: https://tile.openstreetmap.org;" in policy(response)
        assert "unsafe" not in policy(response)
        # A script inside the page would be blocked by the policy.
        assert re.findall(r"<script(?![^>]*src=)|<style| style=| on\w+=", response.content.decode()) == []

    def test_tile_server_learns_the_host_name_only(self, client: Client) -> None:
        # With Django's default, "same-origin", the tile server gets no referrer and refuses to answer.
        assert client.get("/")["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert client.get("/api/v1/health/live/")["Referrer-Policy"] == "same-origin"

    def test_only_reads_are_allowed(self, client: Client) -> None:
        assert client.post("/").status_code == 405


class TestDocumentation:
    def test_page_uses_no_other_site(self, client: Client) -> None:
        response = client.get("/api/v1/docs/")
        assert response.status_code == 200
        assert re.findall(r'(?:src|href)="(?:https?:)?//', response.content.decode()) == []
        assert "script-src" not in policy(response)  # so scripts fall back to 'self'
        for file in re.findall(r'(?:src|href)="/static/([^"]+)"', response.content.decode()):
            assert finders.find(file), file

    def test_schema(self, client: Client) -> None:
        response = client.get("/api/v1/schema/")
        assert response.status_code == 200
        assert "/api/v1/routes/:" in response.content.decode()


@pytest.mark.parametrize("path", ["/api/v1/health/live/", "/nothing/"])
def test_everything_else_is_strict(client: Client, path: str) -> None:
    assert "openstreetmap" not in policy(client.get(path))
    assert "frame-ancestors 'none'" in policy(client.get(path))

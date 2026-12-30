"""The map page. It is a client of the public API like any other: the places are read by its script, not here."""

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.csp import CSP
from django.views.decorators.csp import csp_override
from django.views.decorators.http import require_safe

TILES = "https://tile.openstreetmap.org"


@require_safe
@csp_override(
    {
        "default-src": [CSP.SELF],
        "img-src": [CSP.SELF, "data:", TILES],
        "object-src": [CSP.NONE],
        "base-uri": [CSP.NONE],
        "form-action": [CSP.SELF],
        "frame-ancestors": [CSP.NONE],
    }
)
def map_page(request: HttpRequest) -> HttpResponse:
    response = render(request, "web/map.html")
    # The tile server refuses requests that do not say which site they come from. This sends the host name only.
    response["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response

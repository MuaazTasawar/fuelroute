from django.conf import settings
from django.contrib import admin
from django.urls import URLPattern, URLResolver, path
from django.utils.csp import CSP
from django.views.decorators.csp import csp_override
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerSplitView

from apps.api.views import RouteView
from apps.common import health
from apps.web.views import map_page

# The documentation page styles itself from JavaScript, and draws its icons from data addresses.
_docs = csp_override(
    {
        "default-src": [CSP.SELF],
        "style-src": [CSP.SELF, CSP.UNSAFE_INLINE],
        "img-src": [CSP.SELF, "data:"],
        "object-src": [CSP.NONE],
        "frame-ancestors": [CSP.NONE],
    }
)

urlpatterns: list[URLPattern | URLResolver] = [
    path("", map_page, name="map"),
    path("api/v1/routes/", RouteView.as_view(), name="routes"),
    # A redirect to the address above would turn a POST into a GET and lose the body.
    path("api/v1/routes", RouteView.as_view(schema=None)),
    path("api/v1/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/v1/docs/", _docs(SpectacularSwaggerSplitView.as_view(url_name="schema")), name="docs"),
    path("api/v1/health/live/", health.live, name="health-live"),
    path("api/v1/health/ready/", health.ready, name="health-ready"),
]

if settings.ADMIN_ENABLED:
    urlpatterns.append(path("admin/", admin.site.urls))

handler400 = "apps.common.errors.bad_request"
handler403 = "apps.common.errors.permission_denied"
handler404 = "apps.common.errors.not_found"
handler500 = "apps.common.errors.server_error"

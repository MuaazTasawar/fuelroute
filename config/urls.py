from django.contrib import admin
from django.urls import path

from apps.common import health

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/health/live/", health.live, name="health-live"),
    path("api/v1/health/ready/", health.ready, name="health-ready"),
]

handler400 = "apps.common.errors.bad_request"
handler403 = "apps.common.errors.permission_denied"
handler404 = "apps.common.errors.not_found"
handler500 = "apps.common.errors.server_error"

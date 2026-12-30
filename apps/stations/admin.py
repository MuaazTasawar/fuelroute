from django.contrib import admin
from django.http import HttpRequest

from .models import ImportRun, Station


class ReadOnlyAdmin(admin.ModelAdmin):
    """Stations change through import_stations only, so the database always matches the files."""

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


@admin.register(Station)
class StationAdmin(ReadOnlyAdmin):
    list_display = ("opis_id", "name", "city", "state", "price", "precision")
    list_filter = ("precision", "state")
    search_fields = ("name", "city", "=opis_id")


@admin.register(ImportRun)
class ImportRunAdmin(ReadOnlyAdmin):
    list_display = ("id", "created_at", "created", "updated", "removed", "total")

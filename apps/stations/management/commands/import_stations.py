from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.stations.importer import ImportFailed, import_files


class Command(BaseCommand):
    help = "Loads fuel prices and station locations into the database. Safe to run again."

    def add_arguments(self, parser: ArgumentParser) -> None:
        data = settings.BASE_DIR / "data"
        parser.add_argument("--prices", type=Path, default=data / "fuel_prices.csv")
        parser.add_argument("--locations", type=Path, default=data / "station_locations.csv")
        parser.add_argument("--allow-removals", action="store_true", help="accept a file that removes many stations")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            result = import_files(options["prices"], options["locations"], allow_removals=options["allow_removals"])
        except (ImportFailed, OSError) as exc:
            raise CommandError(f"Nothing was imported. {exc}") from exc
        self.stdout.write(
            f"Stations: {result.created} created, {result.updated} updated, {result.removed} removed, "
            f"{result.unchanged} unchanged. {result.canadian} Canadian stations left out."
        )
        self.stdout.write("Located by: " + ", ".join(f"{k} {v}" for k, v in result.precision.items()))

from django.db import models


class Station(models.Model):
    """A US truck stop with its price per gallon."""

    class Precision(models.TextChoices):
        EXIT = "exit", "Motorway exit"
        TOWN = "town", "Town centre"
        AMBIGUOUS = "ambiguous", "Best guess of several towns"
        MISSING = "missing", "Unknown"

    opis_id = models.PositiveIntegerField("OPIS truck stop ID", unique=True)
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=160)
    city = models.CharField(max_length=80)
    state = models.CharField(max_length=2, db_index=True)

    # The price list can hold several prices for one station and does not say which is current. The median is used,
    # so one odd entry cannot make a station look cheap; the range is kept to show how certain it is.
    price = models.DecimalField("price per gallon", max_digits=7, decimal_places=4)
    price_min = models.DecimalField(max_digits=7, decimal_places=4)
    price_max = models.DecimalField(max_digits=7, decimal_places=4)
    price_count = models.PositiveSmallIntegerField()

    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    precision = models.CharField(max_length=10, choices=Precision)

    class Meta:
        ordering = ("opis_id",)
        constraints = (
            models.CheckConstraint(condition=models.Q(price__gt=0), name="station_price_positive"),
            models.CheckConstraint(
                condition=models.Q(latitude__isnull=True, longitude__isnull=True, precision="missing")
                # The NULL tests are needed: SQL accepts a row when a check is neither true nor false.
                | (
                    models.Q(latitude__isnull=False, latitude__range=(17, 72))
                    & models.Q(longitude__isnull=False, longitude__range=(-180, -64))
                    & ~models.Q(precision="missing")
                ),
                name="station_position_in_usa_or_missing",
            ),
        )

    def __str__(self) -> str:
        return f"{self.name}, {self.city}, {self.state}"


class ImportRun(models.Model):
    """One successful import that changed something. The newest one tells running servers to reload."""

    created_at = models.DateTimeField(auto_now_add=True)
    prices_sha256 = models.CharField(max_length=64)
    locations_sha256 = models.CharField(max_length=64)
    created = models.PositiveIntegerField()
    updated = models.PositiveIntegerField()
    removed = models.PositiveIntegerField()
    total = models.PositiveIntegerField()

    class Meta:
        ordering = ("-id",)

    def __str__(self) -> str:
        return f"Import {self.pk}: {self.total} stations"

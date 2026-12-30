"""What the route endpoint accepts and returns. The API documentation is generated from these."""

from typing import Any

from django.conf import settings
from rest_framework import serializers

from apps.places.gazetteer import MAX_LENGTH


class TripSerializer(serializers.Serializer[Any]):
    start = serializers.CharField(
        max_length=MAX_LENGTH,
        help_text='"City, ST", a street address with city and state, or "latitude, longitude".',
    )
    finish = serializers.CharField(max_length=MAX_LENGTH, help_text="Same formats as `start`.")
    starting_fuel_gallons = serializers.FloatField(
        required=False,
        min_value=0,
        help_text="Fuel in the tank at the start. Default: a full tank.",
    )

    def validate_starting_fuel_gallons(self, value: float) -> float:
        tank = settings.VEHICLE_RANGE_MILES / settings.VEHICLE_MILES_PER_GALLON
        # Written this way round so that "not a number" fails too.
        if not value <= tank:
            raise serializers.ValidationError(f"The tank holds {tank:g} gallons.")
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        # Ignoring a misspelt field would give a wrong answer without a word.
        if unknown := sorted(set(self.initial_data) - set(self.fields)):
            raise serializers.ValidationError({name: ["Unknown field."] for name in unknown})
        return attrs


class PlaceSerializer(serializers.Serializer[Any]):
    label = serializers.CharField()  # type: ignore[assignment]  # shadows a DRF attribute that is not used here
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()


class SummarySerializer(serializers.Serializer[Any]):
    distance_miles = serializers.FloatField()
    duration_hours = serializers.FloatField(help_text="Driving time without breaks.")
    fuel_stops = serializers.IntegerField()
    total_fuel_cost = serializers.FloatField(help_text="US dollars paid at the fuel stops.")
    total_fuel_cost_with_starting_fuel = serializers.FloatField(
        help_text="The same, plus the starting fuel that was used, at the average price along the route."
    )
    gallons_bought = serializers.FloatField()
    gallons_used = serializers.FloatField()


class StationSerializer(serializers.Serializer[Any]):
    id = serializers.IntegerField(help_text="OPIS truck stop ID.")
    name = serializers.CharField()
    address = serializers.CharField()
    city = serializers.CharField()
    state = serializers.CharField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    position = serializers.ChoiceField(
        choices=["exit", "town"],
        help_text="`exit`: placed at its motorway exit. `town`: only its town is known, so it can be a few miles off.",
    )


class FuelStopSerializer(serializers.Serializer[Any]):
    order = serializers.IntegerField()
    station = StationSerializer()
    mile = serializers.FloatField(help_text="Miles driven from the start.")
    gallons_on_arrival = serializers.FloatField()
    gallons = serializers.FloatField(help_text="Gallons to buy.")
    price_per_gallon = serializers.FloatField()
    cost = serializers.FloatField()


class VehicleSerializer(serializers.Serializer[Any]):
    range_miles = serializers.FloatField()
    miles_per_gallon = serializers.FloatField()
    tank_gallons = serializers.FloatField()
    starting_fuel_gallons = serializers.FloatField()


class MetaSerializer(serializers.Serializer[Any]):
    routing_calls = serializers.IntegerField(help_text="Calls to the routing service for this answer. 0 if cached.")
    address_calls = serializers.IntegerField(help_text="Calls to look up street addresses.")
    routing_service = serializers.CharField()
    stations_considered = serializers.IntegerField()
    took_ms = serializers.IntegerField()


class GeometrySerializer(serializers.Serializer[Any]):
    type = serializers.ChoiceField(choices=["LineString"])
    coordinates = serializers.ListField(
        child=serializers.ListField(child=serializers.FloatField(), min_length=2, max_length=2),
        help_text="GeoJSON order: longitude, latitude.",
    )


class PlanSerializer(serializers.Serializer[Any]):
    start = PlaceSerializer()
    finish = PlaceSerializer()
    summary = SummarySerializer()
    fuel_stops = FuelStopSerializer(many=True)
    vehicle = VehicleSerializer()
    map_url = serializers.CharField(help_text="Opens this trip on a map.")
    meta = MetaSerializer()
    attribution = serializers.CharField()
    geometry = GeometrySerializer()


class ErrorBodySerializer(serializers.Serializer[Any]):
    code = serializers.CharField(help_text="Stable, for programs.")
    message = serializers.CharField(help_text="For people.")
    details = serializers.JSONField(required=False)
    request_id = serializers.CharField(help_text="Quote this when reporting a problem.")


class ErrorSerializer(serializers.Serializer[Any]):
    error = ErrorBodySerializer()

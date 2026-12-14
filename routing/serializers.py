"""DRF serializers for FuelRoute API request validation."""

from django.conf import settings
from rest_framework import serializers


class RouteOptimizeRequestSerializer(serializers.Serializer):
    """Validates origin, destination, and optional corridor_miles."""

    origin = serializers.CharField(
        required=True,
        allow_blank=False,
        max_length=250,
        trim_whitespace=True,
    )
    destination = serializers.CharField(
        required=True,
        allow_blank=False,
        max_length=250,
        trim_whitespace=True,
    )
    corridor_miles = serializers.FloatField(
        required=False,
        min_value=0.5,
        max_value=float(getattr(settings, 'MAX_CORRIDOR_MILES', 50.0)),
    )

    def validate(self, attrs):
        if attrs['origin'].strip().lower() == attrs['destination'].strip().lower():
            raise serializers.ValidationError(
                'Origin and destination must be different locations.'
            )
        return attrs

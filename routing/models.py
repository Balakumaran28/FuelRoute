from django.db import models
from django.db.models import Q


class FuelStation(models.Model):
    """Persisted truckstop fuel station with retail diesel price and coordinates."""

    class GeocodingStatus(models.TextChoices):
        PENDING = 'pending', 'Pending'
        SUCCESS = 'success', 'Success'
        FAILED = 'failed', 'Failed'

    class GeocodingPrecision(models.TextChoices):
        EXACT_ADDRESS = 'exact_address', 'Exact Street Address'
        VERIFIED_POI = 'verified_poi', 'Verified Station/POI'
        ROAD_INTERSECTION = 'road_intersection', 'Highway / Road Intersection'
        CITY_CENTROID = 'city_centroid', 'City Centroid (Approximate)'
        UNVERIFIED = 'unverified', 'Unverified'

    VERIFIED_PRECISIONS = (
        GeocodingPrecision.EXACT_ADDRESS,
        GeocodingPrecision.VERIFIED_POI,
        GeocodingPrecision.ROAD_INTERSECTION,
    )

    opis_truckstop_id = models.IntegerField(unique=True, db_index=True)
    truckstop_name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=10, db_index=True)
    rack_id = models.IntegerField(null=True, blank=True)
    retail_price = models.DecimalField(max_digits=8, decimal_places=5, db_index=True)

    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    geocoding_status = models.CharField(
        max_length=20,
        choices=GeocodingStatus.choices,
        default=GeocodingStatus.PENDING,
        db_index=True,
    )
    geocoding_source = models.CharField(max_length=50, blank=True, default='')
    geocoding_precision = models.CharField(
        max_length=20,
        choices=GeocodingPrecision.choices,
        default=GeocodingPrecision.UNVERIFIED,
        db_index=True,
    )
    geocoding_error = models.TextField(blank=True, default='')
    geocoded_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'fuel_stations'
        ordering = ['opis_truckstop_id']
        indexes = [
            models.Index(
                fields=['geocoding_status', 'latitude', 'longitude'],
                name='idx_station_geo_bbox',
            ),
            models.Index(
                fields=['state', 'city'],
                name='idx_station_state_city',
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(retail_price__gt=0),
                name='chk_positive_retail_price',
            ),
            models.CheckConstraint(
                condition=Q(latitude__isnull=True) | Q(latitude__gte=-90.0, latitude__lte=90.0),
                name='chk_valid_latitude',
            ),
            models.CheckConstraint(
                condition=Q(longitude__isnull=True) | Q(longitude__gte=-180.0, longitude__lte=180.0),
                name='chk_valid_longitude',
            ),
        ]

    def __str__(self) -> str:
        return f"{self.truckstop_name} ({self.city}, {self.state}) - ${self.retail_price}"

    @property
    def is_geocoded(self) -> bool:
        return (
            self.geocoding_status == self.GeocodingStatus.SUCCESS
            and self.latitude is not None
            and self.longitude is not None
        )

from django.contrib import admin

from .models import FuelStation


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):
    list_display = (
        'opis_truckstop_id',
        'truckstop_name',
        'city',
        'state',
        'retail_price',
        'geocoding_status',
        'latitude',
        'longitude',
    )
    list_filter = ('geocoding_status', 'state')
    search_fields = ('opis_truckstop_id', 'truckstop_name', 'city', 'address')
    readonly_fields = ('created_at', 'updated_at', 'geocoded_at')

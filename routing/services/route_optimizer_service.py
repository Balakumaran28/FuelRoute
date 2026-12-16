"""End-to-end route and fuel optimization orchestrator."""

from __future__ import annotations

import logging
import time
from typing import Any

from django.conf import settings

from routing.models import FuelStation
from routing.services.exceptions import InfeasibleRouteError
from routing.services.fuel_calculator import calculate_fuel_summary
from routing.services.geospatial import find_corridor_stations, route_bounding_box
from routing.services.nominatim_client import geocode_us_location
from routing.services.optimizer import optimize_refueling_stops
from routing.services.osrm_client import fetch_driving_route
from routing.services.station_geocoder import US_STATES

logger = logging.getLogger(__name__)


def _simplify_geojson_geometry(geometry: dict[str, Any], max_points: int = 900) -> dict[str, Any]:
    coords = geometry.get('coordinates') or []
    n = len(coords)
    if n <= max_points:
        return geometry
    step = (n - 1) / float(max_points - 1)
    sampled = [coords[int(round(i * step))] for i in range(max_points - 1)]
    sampled.append(coords[-1])
    return {
        'type': geometry.get('type', 'LineString'),
        'coordinates': sampled,
    }


def optimize_journey(
    origin_query: str,
    destination_query: str,
    *,
    corridor_miles: float | None = None,
) -> dict[str, Any]:
    """
    Execute the complete FuelRoute optimization pipeline:
    1. Geocode origin & destination (max 2 Nominatim calls, cached).
    2. Fetch driving route from OSRM (exact 1 call on cache miss, cached).
    3. Filter & project corridor stations locally using DB bbox + vectorized projection.
    4. Compute minimum-cost feasible refueling plan.
    5. Compute fuel conservation & USD expenditure summary.
    """
    t_start = time.perf_counter()
    corridor = (
        float(corridor_miles)
        if corridor_miles is not None
        else float(getattr(settings, 'DEFAULT_CORRIDOR_MILES', 10.0))
    )

    max_range = float(getattr(settings, 'VEHICLE_MAX_RANGE_MILES', 500.0))
    mpg = float(getattr(settings, 'VEHICLE_MPG', 10.0))
    tank_cap = float(getattr(settings, 'VEHICLE_TANK_CAPACITY_GALLONS', 50.0))
    initial_fuel = float(getattr(settings, 'VEHICLE_INITIAL_FUEL_GALLONS', 50.0))

    t_geo_start = time.perf_counter()
    origin_loc, origin_calls = geocode_us_location(origin_query)
    dest_loc, dest_calls = geocode_us_location(destination_query)
    geocoding_time_ms = round((time.perf_counter() - t_geo_start) * 1000.0, 2)
    geocoding_api_calls = origin_calls + dest_calls

    t_route_start = time.perf_counter()
    route, routing_api_calls = fetch_driving_route(
        origin_loc.latitude,
        origin_loc.longitude,
        dest_loc.latitude,
        dest_loc.longitude,
    )
    routing_time_ms = round((time.perf_counter() - t_route_start) * 1000.0, 2)

    t_spatial_start = time.perf_counter()
    candidates = find_corridor_stations(
        route.coordinates,
        corridor,
        route_distance_miles=route.distance_miles,
    )
    geospatial_time_ms = round((time.perf_counter() - t_spatial_start) * 1000.0, 2)

    t_opt_start = time.perf_counter()
    try:
        selected_stops = optimize_refueling_stops(
            candidates,
            route.distance_miles,
            max_range_miles=max_range,
            mpg=mpg,
            tank_capacity_gallons=tank_cap,
            initial_fuel_gallons=initial_fuel,
        )
    except InfeasibleRouteError as exc:
        min_lat, max_lat, min_lon, max_lon = route_bounding_box(route.coordinates, corridor)
        approx_count = FuelStation.objects.filter(
            geocoding_status=FuelStation.GeocodingStatus.SUCCESS,
            geocoding_precision=FuelStation.GeocodingPrecision.CITY_CENTROID,
            state__in=US_STATES,
            latitude__gte=min_lat,
            latitude__lte=max_lat,
            longitude__gte=min_lon,
            longitude__lte=max_lon,
        ).count()
        unverified_us_count = FuelStation.objects.filter(
            geocoding_status=FuelStation.GeocodingStatus.FAILED,
            state__in=US_STATES,
        ).count()
        if approx_count > 0 or unverified_us_count > 0:
            raise InfeasibleRouteError(
                f"{exc.message} Insufficient verified station data: {approx_count} approximate "
                f"(city-centroid) corridor stations were excluded for accuracy, and "
                f"{unverified_us_count} US stations in the dataset lack verified coordinates.",
                error_code='insufficient_verified_station_data',
                details={
                    'verified_candidates': len(candidates),
                    'excluded_approximate_stations': approx_count,
                    'unverified_us_stations': unverified_us_count,
                },
            ) from exc
        raise
    optimization_time_ms = round((time.perf_counter() - t_opt_start) * 1000.0, 2)

    summary = calculate_fuel_summary(
        route.distance_miles,
        selected_stops,
        mpg=mpg,
        initial_fuel_gallons=initial_fuel,
    )

    total_time_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
    cache_hit = origin_loc.cache_hit and dest_loc.cache_hit and route.cache_hit

    logger.info(
        "Optimized '%s' -> '%s': %.1f mi, %d candidates, %d stops, $%s, %.1f ms (api_calls=%d)",
        origin_loc.name,
        dest_loc.name,
        route.distance_miles,
        len(candidates),
        len(selected_stops),
        summary.total_en_route_fuel_cost_usd,
        total_time_ms,
        geocoding_api_calls + routing_api_calls,
    )

    return {
        'success': True,
        'route': {
            'origin': {
                'name': origin_loc.name,
                'display_name': origin_loc.display_name,
                'latitude': round(origin_loc.latitude, 6),
                'longitude': round(origin_loc.longitude, 6),
            },
            'destination': {
                'name': dest_loc.name,
                'display_name': dest_loc.display_name,
                'latitude': round(dest_loc.latitude, 6),
                'longitude': round(dest_loc.longitude, 6),
            },
            'distance_miles': round(route.distance_miles, 2),
            'duration_minutes': round(route.duration_minutes, 1),
            'geometry': _simplify_geojson_geometry(route.geometry),
        },
        'vehicle': {
            'max_range_miles': int(max_range),
            'mileage_mpg': int(mpg),
            'tank_capacity_gallons': int(tank_cap),
            'initial_fuel_gallons': int(initial_fuel),
        },
        'fuel_summary': {
            'total_fuel_consumed_gallons': round(summary.total_fuel_consumed_gallons, 2),
            'initial_fuel_used_gallons': round(summary.initial_fuel_used_gallons, 2),
            'fuel_purchased_gallons': round(summary.fuel_purchased_gallons, 2),
            'fuel_remaining_gallons': round(summary.fuel_remaining_gallons, 2),
            'total_en_route_fuel_cost_usd': float(summary.total_en_route_fuel_cost_usd),
        },
        'fuel_stops': [
            {
                'sequence': stop.sequence,
                'station_id': stop.opis_truckstop_id,
                'station_name': stop.truckstop_name,
                'address': stop.address,
                'city': stop.city,
                'state': stop.state,
                'latitude': round(stop.latitude, 6),
                'longitude': round(stop.longitude, 6),
                'retail_price_per_gallon': float(stop.retail_price_per_gallon),
                'distance_from_origin_miles': stop.distance_from_origin_miles,
                'distance_from_previous_stop_miles': stop.distance_from_previous_stop_miles,
                'lateral_distance_miles': stop.lateral_distance_miles,
                'fuel_remaining_on_arrival_gallons': round(stop.fuel_remaining_on_arrival_gallons, 2),
                'fuel_purchased_gallons': round(stop.fuel_purchased_gallons, 2),
                'fuel_remaining_after_purchase_gallons': round(
                    stop.fuel_remaining_after_purchase_gallons, 2
                ),
                'stop_cost_usd': float(stop.stop_cost_usd),
                'geocoding_precision': stop.geocoding_precision,
                'geocoding_source': stop.geocoding_source,
            }
            for stop in selected_stops
        ],
        'optimization': {
            'algorithm': 'minimum_cost_refueling',
            'verified_precision_only': True,
            'candidate_stations': len(candidates),
            'selected_stations': len(selected_stops),
            'corridor_miles': corridor,
            'detour_note': (
                'Station positions are projected onto the primary OSRM route; '
                'individual off-route road detours are not separately routed.'
            ),
        },
        'performance': {
            'total_processing_time_ms': total_time_ms,
            'geocoding_time_ms': geocoding_time_ms,
            'routing_time_ms': routing_time_ms,
            'geospatial_time_ms': geospatial_time_ms,
            'optimization_time_ms': optimization_time_ms,
            'geocoding_api_calls': geocoding_api_calls,
            'routing_api_calls': routing_api_calls,
            'cache_hit': cache_hit,
        },
    }

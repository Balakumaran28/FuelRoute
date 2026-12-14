"""OSRM driving route client with single-request enforcement and caching."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from routing.services.exceptions import (
    ExternalServiceError,
    RouteNotFoundError,
    ValidationError,
)

logger = logging.getLogger(__name__)

METERS_PER_MILE = 1609.344


@dataclass(frozen=True)
class RouteResult:
    """Normalized OSRM driving route."""

    distance_miles: float
    duration_minutes: float
    geometry: dict
    coordinates: list[tuple[float, float]]  # [(lat, lon), ...]
    cache_hit: bool = False


def _route_cache_key(
    o_lat: float,
    o_lon: float,
    d_lat: float,
    d_lon: float,
    profile: str = 'driving',
) -> str:
    raw = f"{o_lat:.5f},{o_lon:.5f}->{d_lat:.5f},{d_lon:.5f}:{profile}"
    digest = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]
    return f"fuelroute:route:{digest}"


def _validate_coord(lat: float, lon: float, label: str) -> None:
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise ValidationError(f"Invalid {label} coordinates: ({lat}, {lon}).")


def fetch_driving_route(
    origin_lat: float,
    origin_lon: float,
    dest_lat: float,
    dest_lon: float,
    *,
    session: requests.Session | None = None,
) -> tuple[RouteResult, int]:
    """
    Fetch a single driving route from OSRM between origin and destination.

    Makes at most ONE external HTTP request on a cache miss, and ZERO on a hit.
    Returns (RouteResult, external_api_calls_made).
    """
    _validate_coord(origin_lat, origin_lon, 'origin')
    _validate_coord(dest_lat, dest_lon, 'destination')

    key = _route_cache_key(origin_lat, origin_lon, dest_lat, dest_lon, 'driving')
    cached = cache.get(key)
    if cached is not None:
        return (
            RouteResult(
                distance_miles=cached['distance_miles'],
                duration_minutes=cached['duration_minutes'],
                geometry=cached['geometry'],
                coordinates=[tuple(pt) for pt in cached['coordinates']],
                cache_hit=True,
            ),
            0,
        )

    base_url = getattr(
        settings,
        'OSRM_BASE_URL',
        'https://router.project-osrm.org/route/v1/driving/',
    ).rstrip('/')
    timeout = float(getattr(settings, 'OSRM_TIMEOUT_SECONDS', 15))
    url = f"{base_url}/{origin_lon:.6f},{origin_lat:.6f};{dest_lon:.6f},{dest_lat:.6f}"

    client = session or requests
    try:
        resp = client.get(
            url,
            params={
                'overview': 'full',
                'geometries': 'geojson',
                'steps': 'false',
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
    except requests.Timeout as exc:
        logger.warning("OSRM timeout for %s: %s", url, exc)
        raise ExternalServiceError('Routing service timed out.') from exc
    except requests.RequestException as exc:
        logger.warning("OSRM request error for %s: %s", url, exc)
        raise ExternalServiceError('Routing service request failed.') from exc
    except ValueError as exc:
        logger.warning("OSRM invalid JSON response: %s", exc)
        raise ExternalServiceError('Routing service returned invalid JSON.') from exc

    code = payload.get('code')
    routes = payload.get('routes') or []
    if code != 'Ok' or not routes:
        raise RouteNotFoundError('No driving route found between the specified locations.')

    route = routes[0]
    geometry = route.get('geometry') or {}
    raw_coords = geometry.get('coordinates') or []
    if geometry.get('type') != 'LineString' or len(raw_coords) < 2:
        raise ExternalServiceError('Routing service returned invalid route geometry.')

    try:
        distance_meters = float(route['distance'])
        duration_seconds = float(route['duration'])
    except (KeyError, TypeError, ValueError) as exc:
        raise ExternalServiceError('Routing service returned invalid distance/duration.') from exc

    if distance_meters <= 0:
        raise RouteNotFoundError('Route distance must be greater than zero.')

    lat_lon_coords: list[tuple[float, float]] = []
    for pt in raw_coords:
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            raise ExternalServiceError('Routing service returned malformed coordinate pair.')
        lon = float(pt[0])
        lat = float(pt[1])
        lat_lon_coords.append((lat, lon))

    distance_miles = distance_meters / METERS_PER_MILE
    duration_minutes = duration_seconds / 60.0

    ttl = int(getattr(settings, 'ROUTE_CACHE_TTL', 3600))
    cache.set(
        key,
        {
            'distance_miles': distance_miles,
            'duration_minutes': duration_minutes,
            'geometry': geometry,
            'coordinates': [list(pt) for pt in lat_lon_coords],
        },
        timeout=ttl,
    )

    return (
        RouteResult(
            distance_miles=distance_miles,
            duration_minutes=duration_minutes,
            geometry=geometry,
            coordinates=lat_lon_coords,
            cache_hit=False,
        ),
        1,
    )

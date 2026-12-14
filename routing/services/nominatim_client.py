"""Nominatim geocoding client for origin and destination resolution within the USA."""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from routing.services.exceptions import (
    ExternalServiceError,
    LocationNotFoundError,
    ValidationError,
)

logger = logging.getLogger(__name__)

_RATE_LOCK = threading.Lock()
_LAST_REQUEST_TS = 0.0


@dataclass(frozen=True)
class GeocodedLocation:
    """Validated US location resolved via Nominatim."""

    name: str
    display_name: str
    latitude: float
    longitude: float
    cache_hit: bool = False


def _normalize_query(query: str) -> str:
    return ' '.join(query.strip().lower().split())


def _cache_key(normalized_query: str) -> str:
    digest = hashlib.sha256(normalized_query.encode('utf-8')).hexdigest()[:24]
    return f"fuelroute:geocode:{digest}"


def _respect_rate_limit() -> None:
    global _LAST_REQUEST_TS
    min_interval = float(getattr(settings, 'NOMINATIM_MIN_INTERVAL_SECONDS', 1.1))
    with _RATE_LOCK:
        now = time.monotonic()
        elapsed = now - _LAST_REQUEST_TS
        if elapsed < min_interval:
            time.sleep(min_interval - elapsed)
        _LAST_REQUEST_TS = time.monotonic()


def geocode_us_location(
    query: str,
    *,
    session: requests.Session | None = None,
) -> tuple[GeocodedLocation, int]:
    """
    Geocode a location string within the United States using Nominatim.

    Returns (GeocodedLocation, external_api_calls_made).
    """
    if not isinstance(query, str) or not query.strip():
        raise ValidationError('Location query must be a non-empty string.')

    cleaned = ' '.join(query.strip().split())
    if len(cleaned) > 250:
        raise ValidationError('Location query exceeds maximum length of 250 characters.')

    norm = _normalize_query(cleaned)
    key = _cache_key(norm)
    cached = cache.get(key)
    if cached is not None:
        return (
            GeocodedLocation(
                name=cleaned,
                display_name=cached['display_name'],
                latitude=cached['latitude'],
                longitude=cached['longitude'],
                cache_hit=True,
            ),
            0,
        )

    _respect_rate_limit()

    url = getattr(settings, 'NOMINATIM_BASE_URL', 'https://nominatim.openstreetmap.org/search')
    user_agent = getattr(
        settings,
        'NOMINATIM_USER_AGENT',
        'FuelRoute/1.0 (Spotter.ai Backend Assessment)',
    )
    timeout = float(getattr(settings, 'NOMINATIM_TIMEOUT_SECONDS', 10))

    client = session or requests
    try:
        resp = client.get(
            url,
            params={
                'q': cleaned,
                'format': 'json',
                'countrycodes': 'us',
                'limit': 1,
                'addressdetails': 1,
            },
            headers={'User-Agent': user_agent},
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
    except requests.Timeout as exc:
        logger.warning("Nominatim timeout for query '%s': %s", cleaned, exc)
        raise ExternalServiceError(
            f"Geocoding service timed out for '{cleaned}'."
        ) from exc
    except requests.RequestException as exc:
        logger.warning("Nominatim request error for query '%s': %s", cleaned, exc)
        raise ExternalServiceError(
            f"Geocoding service failed for '{cleaned}'."
        ) from exc
    except ValueError as exc:
        logger.warning("Invalid JSON from Nominatim for query '%s': %s", cleaned, exc)
        raise ExternalServiceError('Geocoding service returned invalid JSON.') from exc

    if not isinstance(payload, list) or not payload:
        raise LocationNotFoundError(
            f"Location '{cleaned}' was not found within the United States."
        )

    top = payload[0]
    try:
        lat = float(top['lat'])
        lon = float(top['lon'])
    except (KeyError, TypeError, ValueError) as exc:
        raise ExternalServiceError('Geocoding service returned invalid coordinates.') from exc

    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise ExternalServiceError('Geocoding service returned out-of-range coordinates.')

    address = top.get('address') or {}
    country_code = str(address.get('country_code', 'us')).lower()
    if country_code and country_code != 'us':
        raise LocationNotFoundError(
            f"Location '{cleaned}' is outside the United States."
        )

    display_name = str(top.get('display_name') or cleaned)
    ttl = int(getattr(settings, 'GEOCODE_CACHE_TTL', 86400))
    cache.set(
        key,
        {
            'display_name': display_name,
            'latitude': lat,
            'longitude': lon,
        },
        timeout=ttl,
    )

    return (
        GeocodedLocation(
            name=cleaned,
            display_name=display_name,
            latitude=lat,
            longitude=lon,
            cache_hit=False,
        ),
        1,
    )

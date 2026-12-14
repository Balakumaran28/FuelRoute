"""Station geocoding pipeline using US Census Batch Geocoder and rate-limited Nominatim fallback."""

from __future__ import annotations

import csv
import io
import logging
import time
from dataclasses import dataclass
from typing import Iterable

import requests
from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

from routing.models import FuelStation

logger = logging.getLogger(__name__)

US_STATES = {
    'AL', 'AK', 'AZ', 'AR', 'CA', 'CO', 'CT', 'DE', 'FL', 'GA',
    'HI', 'ID', 'IL', 'IN', 'IA', 'KS', 'KY', 'LA', 'ME', 'MD',
    'MA', 'MI', 'MN', 'MS', 'MO', 'MT', 'NE', 'NV', 'NH', 'NJ',
    'NM', 'NY', 'NC', 'ND', 'OH', 'OK', 'OR', 'PA', 'RI', 'SC',
    'SD', 'TN', 'TX', 'UT', 'VT', 'VA', 'WA', 'WV', 'WI', 'WY',
    'DC',
}


@dataclass
class GeocodeReport:
    """Summary of a station geocoding run."""

    attempted: int = 0
    census_matched: int = 0
    nominatim_matched: int = 0
    failed: int = 0
    skipped_non_us: int = 0


def _valid_coords(lat: float, lon: float) -> bool:
    return -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0 and not (lat == 0.0 and lon == 0.0)


def _geocode_census_batch(
    stations: list[FuelStation],
    *,
    session: requests.Session | None = None,
) -> dict[int, tuple[float, float]]:
    """
    Submit up to 1,000 US stations to the US Census Batch Geocoder.
    Returns mapping of {station.id: (lat, lon)} for matched stations.
    """
    if not stations:
        return {}

    buf = io.StringIO()
    writer = csv.writer(buf)
    for st in stations:
        writer.writerow([st.id, st.address, st.city, st.state, ''])

    csv_bytes = buf.getvalue().encode('utf-8')
    client = session or requests.Session()
    url = getattr(
        settings,
        'CENSUS_GEOCODER_URL',
        'https://geocoding.geo.census.gov/geocoder/locations/addressbatch',
    )
    timeout = getattr(settings, 'CENSUS_TIMEOUT_SECONDS', 60)

    try:
        resp = client.post(
            url,
            files={'addressFile': ('stations.csv', csv_bytes, 'text/csv')},
            data={'benchmark': 'Public_AR_Current'},
            timeout=timeout,
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        logger.warning("US Census Batch Geocoder request failed: %s", exc)
        return {}

    matched: dict[int, tuple[float, float]] = {}
    reader = csv.reader(io.StringIO(resp.text))
    for row in reader:
        if len(row) < 6:
            continue
        try:
            st_id = int(row[0].strip())
        except ValueError:
            continue
        match_status = row[2].strip()
        if match_status != 'Match':
            continue
        coords_str = row[5].strip()
        if ',' not in coords_str:
            continue
        try:
            lon_str, lat_str = coords_str.split(',', 1)
            lon = float(lon_str.strip())
            lat = float(lat_str.strip())
            if _valid_coords(lat, lon):
                matched[st_id] = (lat, lon)
        except ValueError:
            continue

    return matched


class _NominatimRateLimiter:
    """Enforces minimum interval between Nominatim requests."""

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._last_call = 0.0

    def wait(self) -> None:
        elapsed = time.monotonic() - self._last_call
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self._last_call = time.monotonic()


def _query_nominatim(
    query: str,
    *,
    session: requests.Session,
    limiter: _NominatimRateLimiter,
) -> tuple[float, float] | None:
    limiter.wait()
    url = getattr(settings, 'NOMINATIM_BASE_URL', 'https://nominatim.openstreetmap.org/search')
    user_agent = getattr(settings, 'NOMINATIM_USER_AGENT', 'FuelRoute/1.0')
    timeout = getattr(settings, 'NOMINATIM_TIMEOUT_SECONDS', 10)
    try:
        resp = session.get(
            url,
            params={'q': query, 'format': 'json', 'countrycodes': 'us', 'limit': 1},
            headers={'User-Agent': user_agent},
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list) or not data:
            return None
        lat = float(data[0]['lat'])
        lon = float(data[0]['lon'])
        if _valid_coords(lat, lon):
            return (lat, lon)
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        logger.debug("Nominatim query failed for '%s': %s", query, exc)
    return None


def geocode_stations(
    *,
    retry_failed: bool = False,
    limit: int | None = None,
    batch_size: int = 150,
    use_nominatim_fallback: bool = True,
    nominatim_limit: int | None = None,
    skip_census: bool = False,
    session: requests.Session | None = None,
) -> GeocodeReport:
    """
    Geocode pending (and optionally failed) FuelStation records.

    Strategy:
    1. Non-US states/provinces are marked failed with a clear reason.
    2. US stations are submitted in batches to the US Census Batch Geocoder.
    3. Unmatched US stations can fall back to rate-limited Nominatim
       (full address first, then city+state with in-run city caching).
    """
    statuses = [FuelStation.GeocodingStatus.PENDING]
    if retry_failed:
        statuses.append(FuelStation.GeocodingStatus.FAILED)

    qs = FuelStation.objects.filter(geocoding_status__in=statuses).order_by('opis_truckstop_id')
    if limit is not None and limit > 0:
        qs = qs[:limit]

    stations = list(qs)
    report = GeocodeReport(attempted=len(stations))
    if not stations:
        return report

    client = session or requests.Session()
    now = timezone.now()

    us_stations: list[FuelStation] = []
    non_us_stations: list[FuelStation] = []
    for st in stations:
        if st.state.upper() in US_STATES:
            us_stations.append(st)
        else:
            st.geocoding_status = FuelStation.GeocodingStatus.FAILED
            st.geocoding_source = 'validation'
            st.geocoding_error = f"Non-US state/province: {st.state}"
            st.geocoded_at = now
            non_us_stations.append(st)
            report.skipped_non_us += 1
            report.failed += 1

    if non_us_stations:
        FuelStation.objects.bulk_update(
            non_us_stations,
            ['geocoding_status', 'geocoding_source', 'geocoding_error', 'geocoded_at'],
            batch_size=500,
        )

    unmatched_us: list[FuelStation] = []
    if skip_census:
        unmatched_us = list(us_stations)
    else:
        for i in range(0, len(us_stations), batch_size):
            chunk = us_stations[i : i + batch_size]
            matches = _geocode_census_batch(chunk, session=client)
            updated_chunk: list[FuelStation] = []
            for st in chunk:
                coords = matches.get(st.id)
                if coords:
                    st.latitude, st.longitude = coords
                    st.geocoding_status = FuelStation.GeocodingStatus.SUCCESS
                    st.geocoding_source = 'census_geocoder'
                    st.geocoding_error = ''
                    st.geocoded_at = timezone.now()
                    updated_chunk.append(st)
                    report.census_matched += 1
                else:
                    unmatched_us.append(st)

            if updated_chunk:
                close_old_connections()
                FuelStation.objects.bulk_update(
                    updated_chunk,
                    [
                        'latitude',
                        'longitude',
                        'geocoding_status',
                        'geocoding_source',
                        'geocoding_error',
                        'geocoded_at',
                    ],
                    batch_size=500,
                )

    if unmatched_us and use_nominatim_fallback:
        min_interval = getattr(settings, 'NOMINATIM_MIN_INTERVAL_SECONDS', 1.1)
        limiter = _NominatimRateLimiter(min_interval)
        city_cache: dict[tuple[str, str], tuple[float, float] | None] = {}

        targets = unmatched_us[:nominatim_limit] if nominatim_limit else unmatched_us
        remainder = unmatched_us[len(targets):]

        batch_save: list[FuelStation] = []
        for st in targets:
            city_key = (st.city.strip().lower(), st.state.strip().upper())
            if city_key not in city_cache:
                coords = _query_nominatim(
                    f"{st.city}, {st.state}, USA",
                    session=client,
                    limiter=limiter,
                )
                city_cache[city_key] = coords
            else:
                coords = city_cache[city_key]

            if coords:
                st.latitude, st.longitude = coords
                st.geocoding_status = FuelStation.GeocodingStatus.SUCCESS
                st.geocoding_source = 'nominatim_city'
                st.geocoding_error = ''
                st.geocoded_at = timezone.now()
                report.nominatim_matched += 1
            else:
                st.geocoding_status = FuelStation.GeocodingStatus.FAILED
                st.geocoding_source = 'nominatim_city'
                st.geocoding_error = 'No geocoding match from Census or Nominatim'
                st.geocoded_at = timezone.now()
                report.failed += 1

            batch_save.append(st)
            if len(batch_save) >= 50:
                FuelStation.objects.bulk_update(
                    batch_save,
                    [
                        'latitude',
                        'longitude',
                        'geocoding_status',
                        'geocoding_source',
                        'geocoding_error',
                        'geocoded_at',
                    ],
                )
                batch_save.clear()

        if batch_save:
            FuelStation.objects.bulk_update(
                batch_save,
                [
                    'latitude',
                    'longitude',
                    'geocoding_status',
                    'geocoding_source',
                    'geocoding_error',
                    'geocoded_at',
                ],
            )

        if remainder:
            for st in remainder:
                st.geocoding_status = FuelStation.GeocodingStatus.FAILED
                st.geocoding_source = 'census_geocoder'
                st.geocoding_error = 'Unmatched by Census; Nominatim limit reached'
                st.geocoded_at = timezone.now()
                report.failed += 1
            FuelStation.objects.bulk_update(
                remainder,
                ['geocoding_status', 'geocoding_source', 'geocoding_error', 'geocoded_at'],
                batch_size=500,
            )
    elif unmatched_us:
        for st in unmatched_us:
            st.geocoding_status = FuelStation.GeocodingStatus.FAILED
            st.geocoding_source = 'census_geocoder'
            st.geocoding_error = 'No match from US Census Geocoder'
            st.geocoded_at = timezone.now()
            report.failed += 1
        FuelStation.objects.bulk_update(
            unmatched_us,
            ['geocoding_status', 'geocoding_source', 'geocoding_error', 'geocoded_at'],
            batch_size=500,
        )

    logger.info(
        "Station geocoding complete: attempted=%d census=%d nominatim=%d failed=%d non_us=%d",
        report.attempted,
        report.census_matched,
        report.nominatim_matched,
        report.failed,
        report.skipped_non_us,
    )
    return report

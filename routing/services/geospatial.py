"""Geospatial route processing, corridor prefiltering, and segment projection."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

import numpy as np

from routing.models import FuelStation
from routing.services.station_geocoder import US_STATES

EARTH_RADIUS_MILES = 3958.7613
MILES_PER_DEG_LAT = 69.0


@dataclass(frozen=True)
class CandidateStation:
    """A geocoded fuel station projected onto the driving route."""

    station_id: int
    opis_truckstop_id: int
    truckstop_name: str
    address: str
    city: str
    state: str
    latitude: float
    longitude: float
    retail_price: Decimal
    route_position_miles: float
    lateral_distance_miles: float
    geocoding_precision: str = FuelStation.GeocodingPrecision.EXACT_ADDRESS
    geocoding_source: str = 'census_geocoder'


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in miles between two (lat, lon) points."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_MILES * math.asin(min(1.0, math.sqrt(a)))


def compute_cumulative_distances(coords: list[tuple[float, float]]) -> np.ndarray:
    """
    Compute cumulative great-circle distances (miles) along a polyline of (lat, lon) points.
    Returns a 1D numpy array of length len(coords) starting at 0.0.
    """
    n = len(coords)
    if n == 0:
        return np.array([], dtype=np.float64)
    if n == 1:
        return np.array([0.0], dtype=np.float64)

    arr = np.asarray(coords, dtype=np.float64)
    lat_rad = np.radians(arr[:, 0])
    lon_rad = np.radians(arr[:, 1])

    dlat = np.diff(lat_rad)
    dlon = np.diff(lon_rad)
    a = (
        np.sin(dlat / 2.0) ** 2
        + np.cos(lat_rad[:-1]) * np.cos(lat_rad[1:]) * np.sin(dlon / 2.0) ** 2
    )
    seg_miles = 2.0 * EARTH_RADIUS_MILES * np.arcsin(np.minimum(1.0, np.sqrt(a)))
    cum = np.empty(n, dtype=np.float64)
    cum[0] = 0.0
    cum[1:] = np.cumsum(seg_miles)
    return cum


def route_bounding_box(
    coords: list[tuple[float, float]],
    corridor_miles: float,
) -> tuple[float, float, float, float]:
    """
    Compute a padded (min_lat, max_lat, min_lon, max_lon) bounding box around the route.
    """
    arr = np.asarray(coords, dtype=np.float64)
    min_lat = float(np.min(arr[:, 0]))
    max_lat = float(np.max(arr[:, 0]))
    min_lon = float(np.min(arr[:, 1]))
    max_lon = float(np.max(arr[:, 1]))

    lat_pad = (corridor_miles + 2.0) / MILES_PER_DEG_LAT
    max_abs_lat = min(85.0, max(abs(min_lat), abs(max_lat)) + lat_pad)
    cos_lat = max(0.1, math.cos(math.radians(max_abs_lat)))
    lon_pad = (corridor_miles + 2.0) / (MILES_PER_DEG_LAT * cos_lat)

    return (
        max(-90.0, min_lat - lat_pad),
        min(90.0, max_lat + lat_pad),
        max(-180.0, min_lon - lon_pad),
        min(180.0, max_lon + lon_pad),
    )


def find_corridor_stations(
    route_coords: list[tuple[float, float]],
    corridor_miles: float,
    *,
    stations: Iterable[FuelStation] | None = None,
    route_distance_miles: float | None = None,
) -> list[CandidateStation]:
    """
    Identify and project geocoded stations within `corridor_miles` of `route_coords`.

    Uses vectorized segment projection in local equirectangular tangent space
    (miles) followed by exact Haversine lateral-distance verification.
    If `route_distance_miles` is provided (from OSRM), projected route positions
    are scaled proportionally so the final route node matches OSRM total distance.
    """
    if len(route_coords) < 2:
        return []

    cum_dist = compute_cumulative_distances(route_coords)
    geom_total = float(cum_dist[-1])
    if geom_total <= 0.0:
        return []

    scale_to_osrm = (
        float(route_distance_miles) / geom_total
        if route_distance_miles and route_distance_miles > 0
        else 1.0
    )

    if stations is None:
        min_lat, max_lat, min_lon, max_lon = route_bounding_box(route_coords, corridor_miles)
        station_list = list(
            FuelStation.objects.filter(
                geocoding_status=FuelStation.GeocodingStatus.SUCCESS,
                geocoding_precision__in=FuelStation.VERIFIED_PRECISIONS,
                state__in=US_STATES,
                latitude__gte=min_lat,
                latitude__lte=max_lat,
                longitude__gte=min_lon,
                longitude__lte=max_lon,
            ).only(
                'id',
                'opis_truckstop_id',
                'truckstop_name',
                'address',
                'city',
                'state',
                'latitude',
                'longitude',
                'retail_price',
                'geocoding_precision',
                'geocoding_source',
            )
        )
    else:
        station_list = [
            s
            for s in stations
            if s.latitude is not None
            and s.longitude is not None
            and -90.0 <= s.latitude <= 90.0
            and -180.0 <= s.longitude <= 180.0
        ]

    if not station_list:
        return []

    route_arr = np.asarray(route_coords, dtype=np.float64)
    ref_lat = float(np.mean(route_arr[:, 0]))
    cos_ref = max(0.1, math.cos(math.radians(ref_lat)))

    # Project route vertices into local tangent-plane miles (x=lon_miles, y=lat_miles)
    rx = route_arr[:, 1] * MILES_PER_DEG_LAT * cos_ref
    ry = route_arr[:, 0] * MILES_PER_DEG_LAT

    ax = rx[:-1]  # (S,)
    ay = ry[:-1]
    bx = rx[1:]
    by = ry[1:]
    abx = bx - ax
    aby = by - ay
    ab_len_sq = abx * abx + aby * aby  # (S,)

    # Segment bounding boxes for fast coarse pruning per station
    seg_min_x = np.minimum(ax, bx) - (corridor_miles + 1.0)
    seg_max_x = np.maximum(ax, bx) + (corridor_miles + 1.0)
    seg_min_y = np.minimum(ay, by) - (corridor_miles + 1.0)
    seg_max_y = np.maximum(ay, by) + (corridor_miles + 1.0)

    candidates: list[CandidateStation] = []
    seen_coords: set[tuple[int, float, float]] = set()

    for st in station_list:
        lat = float(st.latitude)
        lon = float(st.longitude)
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue

        px = lon * MILES_PER_DEG_LAT * cos_ref
        py = lat * MILES_PER_DEG_LAT

        mask = (
            (px >= seg_min_x)
            & (px <= seg_max_x)
            & (py >= seg_min_y)
            & (py <= seg_max_y)
        )
        if not np.any(mask):
            continue

        idxs = np.nonzero(mask)[0]
        apx = px - ax[idxs]
        apy = py - ay[idxs]
        denom = ab_len_sq[idxs]

        t = np.where(denom > 1e-12, (apx * abx[idxs] + apy * aby[idxs]) / np.maximum(denom, 1e-12), 0.0)
        t = np.clip(t, 0.0, 1.0)

        proj_x = ax[idxs] + t * abx[idxs]
        proj_y = ay[idxs] + t * aby[idxs]
        dist_sq = (px - proj_x) ** 2 + (py - proj_y) ** 2

        best_local_pos = int(np.argmin(dist_sq))
        best_seg_idx = int(idxs[best_local_pos])
        best_t = float(t[best_local_pos])

        # Exact projected lat/lon on the best segment
        a_lat, a_lon = route_coords[best_seg_idx]
        b_lat, b_lon = route_coords[best_seg_idx + 1]
        proj_lat = a_lat + best_t * (b_lat - a_lat)
        proj_lon = a_lon + best_t * (b_lon - a_lon)

        lateral_miles = haversine_miles(lat, lon, proj_lat, proj_lon)
        if lateral_miles > corridor_miles:
            continue

        seg_miles = float(cum_dist[best_seg_idx + 1] - cum_dist[best_seg_idx])
        route_pos_miles = (float(cum_dist[best_seg_idx]) + best_t * seg_miles) * scale_to_osrm

        dedup_key = (st.opis_truckstop_id, round(lat, 6), round(lon, 6))
        if dedup_key in seen_coords:
            continue
        seen_coords.add(dedup_key)

        candidates.append(
            CandidateStation(
                station_id=st.id,
                opis_truckstop_id=st.opis_truckstop_id,
                truckstop_name=st.truckstop_name,
                address=st.address,
                city=st.city,
                state=st.state,
                latitude=lat,
                longitude=lon,
                retail_price=st.retail_price,
                route_position_miles=route_pos_miles,
                lateral_distance_miles=lateral_miles,
                geocoding_precision=getattr(
                    st, 'geocoding_precision', FuelStation.GeocodingPrecision.EXACT_ADDRESS
                ),
                geocoding_source=getattr(st, 'geocoding_source', 'census_geocoder'),
            )
        )

    candidates.sort(
        key=lambda c: (
            c.route_position_miles,
            c.lateral_distance_miles,
            c.retail_price,
            c.opis_truckstop_id,
        )
    )
    return candidates

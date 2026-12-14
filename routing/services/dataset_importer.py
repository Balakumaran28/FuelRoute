"""CSV dataset validation, deduplication, and idempotent import service."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pandas as pd
from django.db import transaction

from routing.models import FuelStation
from routing.services.exceptions import DatasetImportError

logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = (
    'OPIS Truckstop ID',
    'Truckstop Name',
    'Address',
    'City',
    'State',
    'Rack ID',
    'Retail Price',
)


@dataclass
class ImportReport:
    """Summary statistics from a CSV import run."""

    total_rows: int = 0
    valid_rows: int = 0
    rejected_rows: int = 0
    duplicate_rows: int = 0
    unique_stations: int = 0
    created_count: int = 0
    updated_count: int = 0
    unchanged_count: int = 0
    rejected_details: list[dict[str, Any]] = field(default_factory=list)


def _clean_str(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ''
    return ' '.join(str(value).strip().split())


def _parse_int(value: Any) -> int | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    s = str(value).strip()
    if not s:
        return None
    return int(float(s)) if '.' in s and float(s).is_integer() else int(s)


def _parse_price(value: Any) -> Decimal | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    try:
        price = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if not price.is_finite() or price <= 0:
        return None
    return price.quantize(Decimal('0.00001'))


def import_fuel_stations_from_csv(file_path: str | Path) -> ImportReport:
    """
    Validate, deduplicate, and idempotently import fuel stations from a CSV file.

    Deduplication strategy:
    - Stations sharing the same `OPIS Truckstop ID` are compared by normalized
      (address, city, state).
    - For identical physical stations with multiple price quotes/rows, the
      record with the lowest valid `Retail Price` is selected while preserving
      the source `opis_truckstop_id`, `rack_id`, and `retail_price`.
    - Existing geocoded coordinates are preserved on re-import unless the
      station's address, city, or state changed.
    """
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        raise DatasetImportError(f"CSV file not found: {path}")

    try:
        df = pd.read_csv(path, dtype=str, keep_default_na=True)
    except Exception as exc:
        raise DatasetImportError(f"Failed to read CSV file '{path}': {exc}") from exc

    df.columns = [str(col).strip() for col in df.columns]
    missing_cols = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing_cols:
        raise DatasetImportError(
            f"CSV is missing required columns: {', '.join(missing_cols)}"
        )

    report = ImportReport(total_rows=len(df))
    deduped: dict[int, dict[str, Any]] = {}

    for idx, row in df.iterrows():
        row_num = int(idx) + 2  # 1-based header + 1-based data row
        try:
            opis_id = _parse_int(row.get('OPIS Truckstop ID'))
            if opis_id is None or opis_id <= 0:
                raise ValueError('Invalid or missing OPIS Truckstop ID')
        except (ValueError, TypeError):
            report.rejected_rows += 1
            if len(report.rejected_details) < 50:
                report.rejected_details.append(
                    {'row': row_num, 'reason': 'Invalid OPIS Truckstop ID'}
                )
            continue

        name = _clean_str(row.get('Truckstop Name'))
        address = _clean_str(row.get('Address'))
        city = _clean_str(row.get('City'))
        state = _clean_str(row.get('State')).upper()

        if not name or not address or not city or not state:
            report.rejected_rows += 1
            if len(report.rejected_details) < 50:
                report.rejected_details.append(
                    {'row': row_num, 'opis_id': opis_id, 'reason': 'Missing name/address/city/state'}
                )
            continue

        retail_price = _parse_price(row.get('Retail Price'))
        if retail_price is None:
            report.rejected_rows += 1
            if len(report.rejected_details) < 50:
                report.rejected_details.append(
                    {'row': row_num, 'opis_id': opis_id, 'reason': 'Invalid or non-positive Retail Price'}
                )
            continue

        try:
            rack_id = _parse_int(row.get('Rack ID'))
        except (ValueError, TypeError):
            rack_id = None

        report.valid_rows += 1

        candidate = {
            'opis_truckstop_id': opis_id,
            'truckstop_name': name[:255],
            'address': address[:255],
            'city': city[:100],
            'state': state[:10],
            'rack_id': rack_id,
            'retail_price': retail_price,
        }

        if opis_id in deduped:
            report.duplicate_rows += 1
            existing = deduped[opis_id]
            same_location = (
                existing['address'].lower() == candidate['address'].lower()
                and existing['city'].lower() == candidate['city'].lower()
                and existing['state'].lower() == candidate['state'].lower()
            )
            if not same_location:
                logger.warning(
                    "Duplicate OPIS ID %s has differing location (%s, %s, %s vs %s, %s, %s); keeping first.",
                    opis_id,
                    existing['address'],
                    existing['city'],
                    existing['state'],
                    candidate['address'],
                    candidate['city'],
                    candidate['state'],
                )
            elif candidate['retail_price'] < existing['retail_price']:
                deduped[opis_id] = candidate
        else:
            deduped[opis_id] = candidate

    report.unique_stations = len(deduped)

    with transaction.atomic():
        existing_stations = {
            s.opis_truckstop_id: s
            for s in FuelStation.objects.filter(opis_truckstop_id__in=deduped.keys())
        }

        to_create: list[FuelStation] = []
        to_update: list[FuelStation] = []

        for opis_id, data in deduped.items():
            existing_obj = existing_stations.get(opis_id)
            if existing_obj is None:
                to_create.append(FuelStation(**data))
                report.created_count += 1
            else:
                location_changed = (
                    existing_obj.address != data['address']
                    or existing_obj.city != data['city']
                    or existing_obj.state != data['state']
                )
                fields_changed = (
                    location_changed
                    or existing_obj.truckstop_name != data['truckstop_name']
                    or existing_obj.rack_id != data['rack_id']
                    or existing_obj.retail_price != data['retail_price']
                )
                if fields_changed:
                    existing_obj.truckstop_name = data['truckstop_name']
                    existing_obj.address = data['address']
                    existing_obj.city = data['city']
                    existing_obj.state = data['state']
                    existing_obj.rack_id = data['rack_id']
                    existing_obj.retail_price = data['retail_price']
                    if location_changed:
                        existing_obj.latitude = None
                        existing_obj.longitude = None
                        existing_obj.geocoding_status = FuelStation.GeocodingStatus.PENDING
                        existing_obj.geocoding_source = ''
                        existing_obj.geocoding_error = ''
                        existing_obj.geocoded_at = None
                    to_update.append(existing_obj)
                    report.updated_count += 1
                else:
                    report.unchanged_count += 1

        if to_create:
            FuelStation.objects.bulk_create(to_create, batch_size=500)
        if to_update:
            FuelStation.objects.bulk_update(
                to_update,
                [
                    'truckstop_name',
                    'address',
                    'city',
                    'state',
                    'rack_id',
                    'retail_price',
                    'latitude',
                    'longitude',
                    'geocoding_status',
                    'geocoding_source',
                    'geocoding_error',
                    'geocoded_at',
                ],
                batch_size=500,
            )

    logger.info(
        "Dataset import complete: total=%d valid=%d rejected=%d duplicates=%d unique=%d created=%d updated=%d unchanged=%d",
        report.total_rows,
        report.valid_rows,
        report.rejected_rows,
        report.duplicate_rows,
        report.unique_stations,
        report.created_count,
        report.updated_count,
        report.unchanged_count,
    )
    return report

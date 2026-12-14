# FuelRoute — US Fuel Cost Route Optimization API

FuelRoute is a Django REST Framework backend and interactive Leaflet.js map application that computes minimum-cost feasible refueling plans for road journeys across the United States.

---

## 1. Problem Statement

Long-distance road trips require choosing where and how much fuel to purchase along a driving route while respecting a vehicle's tank capacity and range limits. Naively selecting the cheapest station in the entire corridor can violate reachability or overfill the tank before reaching an even cheaper station ahead. Furthermore, raw truckstop datasets often lack coordinates and contain highway-exit strings that can degrade routing accuracy if approximated by city centroids.

## 2. Project Objectives

1. Geocode origin and destination locations within the United States (Nominatim, cached).
2. Fetch a real driving route in a single OSRM API call (cached).
3. Filter and project verified US fuel stations within a configurable route corridor using Earth-curvature (Haversine) calculations.
4. Compute the mathematically optimal minimum-cost refueling plan under fixed vehicle constraints.
5. Track exact fuel conservation and USD expenditure separately from the pre-filled initial tank.
6. Exclude approximate city-centroid coordinates from fuel-stop recommendations and distinguish insufficient verified station data from physically impossible routes.

## 3. Key Features

- **Single-Route OSRM Integration**: Exactly 1 OSRM routing call per uncached journey (max 3 external API calls total: 2 Nominatim + 1 OSRM).
- **Geocoding Precision Classification**: Separates `exact_address`, `verified_poi`, and `road_intersection` from excluded `city_centroid` and `unverified` records.
- **Exact Minimum-Cost Refueling Optimizer**: O(N²) greedy lookahead with exact-cent equal-cost stop pruning (`_prune_equal_cost_stops`), verified against an independent Dynamic Programming (DP) solver.
- **Supabase PostgreSQL Backend**: SSL-enforced PostgreSQL via `DATABASE_URL` with connection health checks (`CONN_HEALTH_CHECKS=True`) and zero SQLite fallback.
- **Interactive Leaflet.js Map**: Displays the actual OSRM GeoJSON route, origin/destination pins, numbered fuel-stop markers, per-stop fuel/cost popups, and coordinate precision labels.

## 4. System Architecture

```mermaid
flowchart LR
    UI["Leaflet.js Frontend (GET /)"] --> API["Django REST Framework (/api/v1/route/optimize/)"]
    API --> Cache["Django Cache (Geocode + Route)"]
    API --> Nom["Nominatim Geocoder (US Only)"]
    API --> OSRM["OSRM Route API (1 Call / Route)"]
    API --> DB[("Supabase PostgreSQL\nFuelStation Table")]
    API --> Geo["Geospatial Corridor Filter\n(BBox + Haversine Projection)"]
    Geo --> Opt["Minimum-Cost Optimizer\n(500 mi Range, 10 MPG, 50 gal)"]
    Opt --> Calc["Fuel Accounting\n(Decimal USD, Conservation)"]
    Calc --> API
```

## 5. Technology Stack

- **Backend**: Python 3.13, Django 5.2.20, Django REST Framework 3.18.3
- **Database**: PostgreSQL (Supabase) via `psycopg` 3.3.10 + `psycopg-binary` 3.3.10
- **Geospatial & Data**: NumPy 2.2.6, Pandas 2.3.3, Haversine & tangent-plane segment projection
- **External APIs**: OpenStreetMap Nominatim, OSRM Driving Route API, US Census Batch Geocoder
- **Production Server & Static Files**: Gunicorn 27.0.1, WhiteNoise 6.12.0 (`CompressedManifestStaticFilesStorage`)
- **Frontend**: HTML, CSS, Vanilla JavaScript, Leaflet.js 1.9.4, OpenStreetMap tiles

## 6. Database Architecture

Table `fuel_stations` (`routing.models.FuelStation`):

- **Identity & Pricing**: `opis_truckstop_id` (unique), `truckstop_name`, `address`, `city`, `state`, `rack_id`, `retail_price` (`Decimal(8,5)`, `> 0`)
- **Geospatial & Provenance**: `latitude`, `longitude`, `geocoding_status` (`pending` / `success` / `failed`), `geocoding_source`, `geocoding_precision`, `geocoding_error`, `geocoded_at`
- **Indexes & Constraints**: Composite bounding-box index `idx_station_geo_bbox` (`geocoding_status`, `latitude`, `longitude`), `idx_station_state_city`, positive price check constraint, and valid lat/lon check constraints.

## 7. Vehicle Assumptions

- **Tank Capacity**: 50 gallons
- **Fuel Economy**: 10 miles per gallon (MPG)
- **Maximum Range**: 500 miles
- **Initial Tank State**: Completely full (50 gallons) at the origin
- **Refueling**: Unrestricted partial refueling allowed; never exceeds 50 gallons or drops below 0 gallons

## 8. Fuel-Stop Optimization Algorithm

Implemented in `routing/services/optimizer.py` (`optimize_refueling_stops`):

1. **Primary Objective — Minimize En-Route Expenditure**:
   - Models the origin as a virtual node at mile `0` with `50` gallons and infinite price.
   - At each node, inspects all reachable stations within `500` miles:
     - If a strictly cheaper reachable station exists ahead (nearest first), purchases only enough fuel to reach it (0 if current fuel suffices).
     - Otherwise, if the destination is reachable, purchases only enough fuel to reach the destination.
     - Otherwise, fills to the 50-gallon tank capacity and advances to the cheapest reachable station.
2. **Secondary Objective — Minimize Stops on Equal Cost**:
   - `_prune_equal_cost_stops` removes redundant intermediate stops when skipping them preserves reachability and tank limits and produces equal or lower quantized USD cost (`Decimal('0.01')`, `ROUND_HALF_UP`).

## 9. Fuel Accounting Methodology

Implemented in `routing/services/fuel_calculator.py`:

- `total_fuel_consumed_gallons = route_distance_miles / 10`
- `fuel_purchased_gallons = sum(stop.fuel_purchased_gallons for stop in selected_stops)`
- `fuel_remaining_gallons = initial_fuel_gallons + fuel_purchased_gallons - total_fuel_consumed_gallons`
- `initial_fuel_used_gallons = initial_fuel_gallons - max(0, fuel_remaining_gallons - 0)` (net depletion of the initial 50-gallon tank)
- `total_en_route_fuel_cost_usd = sum(stop.stop_cost_usd)` rounded to 2 decimal places (`ROUND_HALF_UP`)
- **Important**: The initial 50-gallon tank is assumed purchased prior to the trip and is excluded from `total_en_route_fuel_cost_usd`.

## 10. Geocoding Precision Classification

| Precision | Source | Description | Eligible for Routing? |
|---|---|---|:---:|
| `exact_address` | `census_geocoder`, `nominatim_address` | Street-number address match | Yes |
| `verified_poi` | `nominatim_poi` | OSM fuel station or highway service POI match | Yes |
| `road_intersection` | `census_geocoder`, `nominatim_address` | Highway exit or road intersection coordinate | Yes |
| `city_centroid` | `nominatim_city` | City-center fallback coordinate | **No (Excluded)** |
| `unverified` | `census_geocoder`, `nominatim_poi`, `validation` | Unmatched or non-US record | **No (Excluded)** |

## 11. API Documentation

### `GET /api/v1/health/`
Returns database connectivity status and station counts (`total_stations`, `geocoded_stations`).

### `POST /api/v1/route/optimize/`
**Request**:
```json
{
  "origin": "New York, NY",
  "destination": "Chicago, IL",
  "corridor_miles": 10
}
```

**HTTP Status Codes**:
- `200 OK`: Route optimized successfully.
- `400 Bad Request`: Invalid or missing input (`invalid_request`).
- `404 Not Found`: Origin/destination not found in US (`location_not_found`) or no driving route (`route_not_found`).
- `422 Unprocessable Entity`: Insufficient verified station coverage (`insufficient_verified_station_data`) or physically infeasible gap (`infeasible_refueling_strategy`).
- `502 Bad Gateway`: External Nominatim or OSRM API failure (`external_service_error`).

**Sample Response (`200 OK` — `New York, NY -> Chicago, IL`)**:
```json
{
  "success": true,
  "route": {
    "origin": { "name": "New York, NY", "latitude": 40.712728, "longitude": -74.006015 },
    "destination": { "name": "Chicago, IL", "latitude": 41.875562, "longitude": -87.624421 },
    "distance_miles": 790.57,
    "duration_minutes": 890.8,
    "geometry": { "type": "LineString", "coordinates": [] }
  },
  "vehicle": {
    "max_range_miles": 500,
    "mileage_mpg": 10,
    "tank_capacity_gallons": 50,
    "initial_fuel_gallons": 50
  },
  "fuel_summary": {
    "total_fuel_consumed_gallons": 79.06,
    "initial_fuel_used_gallons": 50.0,
    "fuel_purchased_gallons": 29.06,
    "fuel_remaining_gallons": 0.0,
    "total_en_route_fuel_cost_usd": 98.78
  },
  "fuel_stops": [
    {
      "sequence": 1,
      "station_id": 62790,
      "station_name": "7-ELEVEN #40084",
      "address": "US-46/US-1/US-9",
      "city": "Palisades Park",
      "state": "NJ",
      "retail_price_per_gallon": 3.099,
      "distance_from_origin_miles": 4.38,
      "fuel_purchased_gallons": 0.44,
      "stop_cost_usd": 1.36,
      "geocoding_precision": "road_intersection",
      "geocoding_source": "census_geocoder"
    }
  ]
}
```

## 12. Local Installation & Supabase Setup (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` with your `SECRET_KEY` and Supabase `DATABASE_URL` (`postgresql://...`), then run:

```powershell
python manage.py migrate
python manage.py import_fuel_stations --file data/fuel-prices-for-be-assessment.csv
python manage.py geocode_stations --verified-only --limit 100
python manage.py runserver
```

## 13. Environment Variables

See `.env.example`:
- `SECRET_KEY` (required in production when `DEBUG=False`)
- `DEBUG` (`True` locally, `False` in production)
- `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `CORS_ALLOWED_ORIGINS`
- `DATABASE_URL` (PostgreSQL connection string; SSL enforced via `DB_SSLMODE=require`)
- `NOMINATIM_USER_AGENT`, `NOMINATIM_BASE_URL`, `OSRM_BASE_URL`

## 14. Render Deployment

The repository includes `build.sh` and `render.yaml`:
- **Build Command**: `./build.sh` (`pip install -r requirements.txt`, `collectstatic`, `migrate`)
- **Start Command**: `gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --workers 2 --timeout 60`
- **Health Check Path**: `/api/v1/health/`
- Configure `DATABASE_URL`, `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, and `CSRF_TRUSTED_ORIGINS` in the Render dashboard.

## 15. Testing

```powershell
.\.venv\Scripts\python.exe manage.py test routing --keepdb -v 2
```

All external APIs (Nominatim, OSRM, US Census Geocoder) are mocked in the automated test suite (`28` tests covering dataset import, geocoding precision, corridor filtering, DP optimizer parity, equal-cost pruning, and API endpoints).

## 16. Known Limitations

- **Incomplete Verified US Station Coverage**: Only a subset of the 6,626 US stations in the CSV have verified coordinates (`exact_address`, `verified_poi`, or `road_intersection`). `city_centroid` records are intentionally excluded from routing, so long-distance routes such as `New York, NY -> Los Angeles, CA` may return `422 insufficient_verified_station_data`.
- **Intersection Coordinates**: Most Census-matched highway stations resolve to `road_intersection` / highway-exit coordinates rather than exact pump entrances.
- **Corridor Projection Approximation**: Per the single-OSRM-request budget, station detours are approximated by perpendicular projection onto the primary OSRM route rather than individual OSRM detour routing.

## 17. Future Improvements

- Continue rate-limited `--verified-only` Nominatim POI/street geocoding across western US highway corridors (`KS, CO, NE, WY, UT, NV, AZ, NM, CA`).
- Integrate Redis caching for multi-worker production deployments.
- Add optional OSRM detour verification for selected final stops when API budgets allow.

# FuelRoute — US Minimum-Cost Fuel Route Optimizer

FuelRoute is a Django REST Framework backend and interactive Leaflet.js web application that calculates an actual US driving route between an origin and destination, identifies nearby fuel stations along the route corridor, and computes the mathematically optimal minimum-cost refueling plan under fixed vehicle constraints.

Developed as part of the Spotter.ai Django Engineer Internship assessment.

---

## Problem Statement

Given a US starting location and destination:
1. Geocode both locations within the United States.
2. Fetch the actual driving route and GeoJSON geometry using **exactly one** external routing request (on cache miss).
3. Identify fuel stations within a configurable route corridor (default: 10 miles) using local geospatial processing.
4. Determine the minimum-cost feasible refueling strategy for a vehicle with a **500-mile range**, **10 MPG** fuel economy, **50-gallon tank**, and **full initial tank** (initial fuel excluded from en-route expenditure).
5. Enforce fuel conservation, return a structured JSON response, and render the route and fuel stops on an interactive map.

---

## Features

- **Idempotent CSV Pipeline**: Validates, cleans, and deduplicates 8,151 OPIS fuel records (`6,738` unique stations) while preserving source IDs and retail prices.
- **Batch & Fallback Station Geocoding**: Uses the US Census Batch Geocoder first, with a rate-limited Nominatim fallback and explicit failure tracking (`--retry-failed`).
- **3-Call External API Budget**: At most 2 Nominatim calls (origin + destination) and 1 OSRM call per uncached journey; 0 external calls on cache hits.
- **Earth-Curvature Geospatial Engine**: Bounding-box DB prefiltering + vectorized local-tangent segment projection + Haversine lateral offset verification.
- **Provably Optimal Refueling**: Classic greedy minimum-cost refueling algorithm with `Decimal` financial precision and fuel conservation checks.
- **Interactive Leaflet Map**: Renders actual OSRM GeoJSON LineString routes, distinct origin/destination/fuel markers, and detailed stop popups.

---

## Technology Stack

- **Backend**: Python 3.10+, Django 5.2.20, Django REST Framework 3.18.3
- **Database**: PostgreSQL 17 (with `psycopg` 3.3.10) — local SQLite fallback when `DB_NAME` is unset
- **Geospatial & Data**: Pandas 2.3.3, NumPy 2.2.6, Haversine & tangent-plane projection
- **External APIs**: OpenStreetMap Nominatim, OSRM (`router.project-osrm.org`), US Census Batch Geocoder
- **Frontend**: HTML, CSS, Vanilla JavaScript, Leaflet.js 1.9.4, OpenStreetMap tiles

---

## Architecture

```mermaid
flowchart LR
    U[Browser / Postman] -->|POST /api/v1/route/optimize/| API[DRF API View & Serializer]
    API --> ORCH[Route Optimizer Service]
    ORCH -->|1-2 calls, cached| NOM[Nominatim US Geocoder]
    ORCH -->|1 call, cached| OSRM[OSRM Driving Route API]
    ORCH -->|BBox query| DB[(PostgreSQL / FuelStation)]
    ORCH --> GEO[Geospatial Corridor & Projection]
    GEO --> OPT[Minimum-Cost Refueling Optimizer]
    OPT --> CALC[Fuel Conservation Calculator]
    CALC --> API
    U -->|GET /| UI[Leaflet.js Interactive Map]
```

---

## Project Directory Structure

```text
Django_Backend_Api/
├── config/
│   ├── settings.py          # Environment-driven Django, DB, cache, CORS, logging
│   ├── urls.py              # Root URL routing
│   ├── asgi.py / wsgi.py
├── data/
│   └── fuel-prices-for-be-assessment.csv
├── postman/
│   └── FuelRoute.postman_collection.json
├── routing/
│   ├── management/commands/
│   │   ├── import_fuel_stations.py
│   │   └── geocode_stations.py
│   ├── migrations/
│   │   └── 0001_initial.py
│   ├── services/
│   │   ├── dataset_importer.py
│   │   ├── exceptions.py
│   │   ├── fuel_calculator.py
│   │   ├── geospatial.py
│   │   ├── nominatim_client.py
│   │   ├── optimizer.py
│   │   ├── osrm_client.py
│   │   ├── route_optimizer_service.py
│   │   └── station_geocoder.py
│   ├── templates/routing/
│   │   └── index.html
│   ├── tests/
│   │   ├── test_api.py
│   │   ├── test_dataset.py
│   │   ├── test_geospatial.py
│   │   └── test_optimizer.py
│   ├── admin.py
│   ├── models.py
│   ├── serializers.py
│   ├── urls.py
│   └── views.py
├── .env.example
├── .gitignore
├── manage.py
└── requirements.txt
```

---

## Setup & Installation (Windows PowerShell)

### 1. Clone & Create Virtual Environment
```powershell
git clone https://github.com/Balakumaran28/FuelRoute.git
cd FuelRoute
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. PostgreSQL Setup
Create a PostgreSQL database (e.g., via `psql` or pgAdmin):
```sql
CREATE DATABASE fuelroute;
```

### 3. Environment Configuration
Copy `.env.example` to `.env` and fill in your `SECRET_KEY` and PostgreSQL credentials:
```powershell
Copy-Item .env.example .env
```
*(If `DB_NAME` or `DB_PASSWORD` is left blank, `config/settings.py` falls back to `db.sqlite3` for local development.)*

### 4. Database Migrations
```powershell
.\.venv\Scripts\python.exe manage.py migrate
```

### 5. Dataset Import & Station Geocoding
Import the OPIS CSV dataset (idempotent):
```powershell
.\.venv\Scripts\python.exe manage.py import_fuel_stations --file data/fuel-prices-for-be-assessment.csv
```
Geocode stations (US Census Batch Geocoder + rate-limited Nominatim fallback):
```powershell
.\.venv\Scripts\python.exe manage.py geocode_stations --no-nominatim --batch-size 150
.\.venv\Scripts\python.exe manage.py geocode_stations --retry-failed --nominatim-only --nominatim-limit 200
```

### 6. Start the Server
```powershell
.\.venv\Scripts\python.exe manage.py runserver
```
Open `http://127.0.0.1:8000/` in your browser for the interactive Leaflet map.

---

## API Endpoint

### `POST /api/v1/route/optimize/`

**Request Body:**
```json
{
  "origin": "New York, NY",
  "destination": "Chicago, IL",
  "corridor_miles": 10
}
```
(`corridor_miles` is optional, defaults to `10`, range `0.5`–`50`.)

**HTTP Status Codes:**
- `200 OK`: Route and refueling plan calculated.
- `400 Bad Request`: Missing/invalid fields or identical origin and destination.
- `404 Not Found`: Location not found in the USA or no driving route found.
- `422 Unprocessable Entity`: No feasible refueling strategy within 500-mile range.
- `502 Bad Gateway`: External Nominatim or OSRM API timeout/failure.
- `500 Internal Server Error`: Unexpected server error.

### `GET /api/v1/health/`
Returns database readiness (`status`, `total_stations`, `geocoded_stations`).

---

## Methodology & Algorithms

### Dataset Deduplication
- The raw CSV contains **8,151 rows** across **6,738 unique `OPIS Truckstop ID`s** (`1,413` duplicate rows across `678` IDs).
- Rows sharing an `OPIS Truckstop ID` with matching normalized `(address, city, state)` represent multiple price quotes at the same physical truckstop; the importer selects the **lowest valid `Retail Price`** while preserving the source identifier and price.

### Geospatial Corridor & Projection
1. **Database Prefilter**: Computes the route's `(min_lat, max_lat, min_lon, max_lon)` padded by `corridor_miles` using cosine-latitude scaling and queries indexed `FuelStation` records.
2. **Vectorized Segment Projection**: Converts route vertices into local tangent-plane miles, prunes segments by bounding box, and projects each station onto its nearest segment (`t ∈ [0, 1]`).
3. **Earth-Curvature Verification**: Computes exact Haversine lateral distance from the station to its projected point on the segment and filters `lateral_distance_miles <= corridor_miles`.
4. **Limitation**: Due to the 1-OSRM-request budget, individual off-route road detours to stations are not separately routed; lateral offset is reported on every stop.

### Minimum-Cost Refueling Algorithm
Implements the classic optimal refueling algorithm (Khuller, Malekian, & Mestre, 2007) for fixed tank capacity (`50 gal`), linear prices, and unrestricted partial refueling:
1. Model the origin as a virtual node at mile `0.0` with `50.0` gallons and `price = +∞`.
2. At current node `i`, inspect all reachable stations within `500` miles:
   - **If a strictly cheaper station exists**, find the **nearest** one `j*` and buy only enough fuel to reach `j*` (`0` if current fuel suffices).
   - **Else if destination is reachable**, buy only enough fuel to reach the destination (`0` if current fuel suffices).
   - **Else**, fill the tank to `50.0` gallons at `i` (cheaper than all reachable stations ahead) and advance to the cheapest reachable station.
3. Omit any station where `0` gallons were purchased.
4. **Correctness**: Since any fuel bought at `i` when a cheaper station `j*` is reachable could be bought more cheaply at `j*`, buying only enough to reach `j*` dominates; conversely, when `i` is the cheapest reachable node, filling to capacity maximizes cheap fuel carried forward. Complexity is $O(N^2)$ over corridor candidates.

### Fuel Conservation
$$\text{initial\_fuel} + \text{fuel\_purchased} - \text{total\_fuel\_consumed} = \text{fuel\_remaining}$$
The initial 50-gallon tank is assumed purchased prior to departure and is excluded from `total_en_route_fuel_cost_usd`.

---

## Automated Testing

Run the full test suite (all external APIs mocked, no internet required):
```powershell
.\.venv\Scripts\python.exe manage.py test routing -v 2
```

---

## Postman Collection

Import `postman/FuelRoute.postman_collection.json` into Postman. It includes 9 preconfigured requests covering health check, short/medium/long journeys, validation errors, non-US locations, cache-hit testing, and infeasibility.

---

## Troubleshooting

- **PostgreSQL password error**: Ensure `.env` has valid `DB_USER` and `DB_PASSWORD`, or set `DB_ENGINE=sqlite` to use local SQLite.
- **No feasible refueling strategy (422)**: Ensure stations are geocoded (`GET /api/v1/health/`) or increase `corridor_miles` (e.g., `15`–`25` miles) if many highway-exit stations are still pending Nominatim fallback.
- **Nominatim 429/timeout**: Respect the `1.1s` rate limit (`NOMINATIM_MIN_INTERVAL_SECONDS=1.1`) and set a descriptive `NOMINATIM_USER_AGENT`.

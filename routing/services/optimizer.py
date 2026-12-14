"""Minimum-cost refueling optimization service.

Implements the classic greedy minimum-cost refueling algorithm for a vehicle
with fixed tank capacity, linear fuel prices, and unrestricted partial refueling
(Khuller, Malekian, & Mestre, 2007).

Correctness & Complexity:
- Starting from a virtual origin node (pos=0, fuel=tank_capacity, price=+inf),
  at each node i:
  1. Look ahead at all reachable stations j within max_range_miles.
  2. If there is a reachable station j* with strictly lower price (nearest first),
     buy only enough fuel to reach j* (0 if current fuel already suffices).
  3. Otherwise, if destination is reachable, buy only enough fuel to reach
     destination (0 if current fuel suffices).
  4. Otherwise, fill tank to full capacity at station i (since i is cheaper than
     all reachable stations ahead) and advance to the cheapest reachable station.
- Stops where 0 fuel is purchased are omitted from the selected stop sequence.
- Time complexity: O(N^2) worst-case where N is candidate stations along the
  corridor (typically N <= 300, executing in < 1 ms).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Sequence

from routing.services.exceptions import InfeasibleRouteError
from routing.services.geospatial import CandidateStation

EPSILON = 1e-9


@dataclass(frozen=True)
class SelectedFuelStop:
    """A selected refueling stop with exact fuel and cost accounting."""

    sequence: int
    station_id: int
    opis_truckstop_id: int
    truckstop_name: str
    address: str
    city: str
    state: str
    latitude: float
    longitude: float
    retail_price_per_gallon: Decimal
    distance_from_origin_miles: float
    distance_from_previous_stop_miles: float
    lateral_distance_miles: float
    fuel_remaining_on_arrival_gallons: float
    fuel_purchased_gallons: float
    fuel_remaining_after_purchase_gallons: float
    stop_cost_usd: Decimal
    geocoding_precision: str = 'exact_address'
    geocoding_source: str = 'census_geocoder'


def _prune_equal_cost_stops(
    raw_stops: list[dict],
    *,
    mpg: float,
    tank_capacity_gallons: float,
    initial_fuel_gallons: float,
) -> list[dict]:
    """
    Remove redundant intermediate stops when doing so is feasible and produces
    effectively equal total expenditure (<= $0.005 difference, i.e., identical
    to the nearest cent), preferring fewer stops.
    """
    stops = [dict(item) for item in raw_stops]
    changed = True
    while changed and len(stops) >= 2:
        changed = False
        for i in range(len(stops) - 1):
            cur = stops[i]
            nxt = stops[i + 1]
            prev_pos = stops[i - 1]['station'].route_position_miles if i > 0 else 0.0
            prev_after = (
                stops[i - 1]['fuel_after_purchase'] if i > 0 else float(initial_fuel_gallons)
            )
            dist_to_nxt = nxt['station'].route_position_miles - prev_pos
            fuel_at_nxt_without_cur = prev_after - (dist_to_nxt / mpg)
            if fuel_at_nxt_without_cur < -EPSILON:
                continue

            needed_after_nxt = nxt['fuel_after_purchase']
            new_buy_nxt = needed_after_nxt - max(0.0, fuel_at_nxt_without_cur)
            if new_buy_nxt < -EPSILON or max(0.0, fuel_at_nxt_without_cur) + new_buy_nxt > tank_capacity_gallons + EPSILON:
                continue

            old_cents = (
                Decimal(str(cur['fuel_purchased'])) * cur['station'].retail_price
                + Decimal(str(nxt['fuel_purchased'])) * nxt['station'].retail_price
            ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            new_cents = (
                Decimal(str(max(0.0, new_buy_nxt))) * nxt['station'].retail_price
            ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            if new_cents <= old_cents:
                nxt['fuel_on_arrival'] = max(0.0, fuel_at_nxt_without_cur)
                nxt['fuel_purchased'] = max(0.0, new_buy_nxt)
                nxt['fuel_after_purchase'] = nxt['fuel_on_arrival'] + nxt['fuel_purchased']
                stops.pop(i)
                changed = True
                break
    return stops


def optimize_refueling_stops(
    candidates: Sequence[CandidateStation],
    total_distance_miles: float,
    *,
    max_range_miles: float = 500.0,
    mpg: float = 10.0,
    tank_capacity_gallons: float = 50.0,
    initial_fuel_gallons: float = 50.0,
) -> list[SelectedFuelStop]:
    """
    Compute the minimum-cost feasible refueling plan along a route.

    Raises `InfeasibleRouteError` if the vehicle cannot reach the destination
    given the candidate stations and tank capacity constraints.
    """
    if total_distance_miles <= 0:
        return []

    initial_range_miles = initial_fuel_gallons * mpg
    if total_distance_miles <= initial_range_miles + EPSILON:
        return []

    # Filter candidates to valid route positions within [0, total_distance_miles]
    stations = sorted(
        (
            c
            for c in candidates
            if 0.0 <= c.route_position_miles <= total_distance_miles + EPSILON
        ),
        key=lambda c: (
            c.route_position_miles,
            c.retail_price,
            c.lateral_distance_miles,
            c.opis_truckstop_id,
        ),
    )

    if not stations:
        raise InfeasibleRouteError(
            f"Route distance ({total_distance_miles:.1f} miles) exceeds vehicle range "
            f"({max_range_miles:.0f} miles) and no fuel stations were found in the corridor."
        )

    # Virtual origin node at index -1 with infinite price (never purchases)
    n = len(stations)
    cur_idx = -1
    cur_pos = 0.0
    cur_fuel = float(initial_fuel_gallons)
    cur_price = Decimal('999999.99999')

    raw_stops: list[dict] = []

    while True:
        # Find all future stations reachable within max_range_miles from cur_pos
        reachable: list[int] = []
        for j in range(cur_idx + 1, n):
            dist = stations[j].route_position_miles - cur_pos
            if dist < -EPSILON:
                continue
            if dist <= max_range_miles + EPSILON:
                reachable.append(j)
            else:
                break  # stations are sorted by route_position_miles

        dist_to_dest = total_distance_miles - cur_pos
        dest_reachable = dist_to_dest <= max_range_miles + EPSILON

        # Case 1: Look for nearest reachable station strictly cheaper than cur_price
        cheaper_idx: int | None = None
        for j in reachable:
            if stations[j].retail_price < cur_price:
                cheaper_idx = j
                break

        if cheaper_idx is not None:
            next_pos = stations[cheaper_idx].route_position_miles
            seg_dist = max(0.0, next_pos - cur_pos)
            fuel_needed = seg_dist / mpg

            if cur_fuel + EPSILON >= fuel_needed:
                buy_gallons = 0.0
                arrival_fuel = max(0.0, cur_fuel - fuel_needed)
            else:
                buy_gallons = min(tank_capacity_gallons - cur_fuel, fuel_needed - cur_fuel)
                arrival_fuel = 0.0

            if cur_idx >= 0 and buy_gallons > EPSILON:
                raw_stops.append(
                    {
                        'station': stations[cur_idx],
                        'fuel_on_arrival': cur_fuel,
                        'fuel_purchased': buy_gallons,
                        'fuel_after_purchase': cur_fuel + buy_gallons,
                    }
                )

            cur_idx = cheaper_idx
            cur_pos = next_pos
            cur_fuel = arrival_fuel
            cur_price = stations[cheaper_idx].retail_price
            continue

        # Case 2: No cheaper station ahead. If destination is reachable, buy only what's needed.
        if dest_reachable:
            fuel_needed = max(0.0, dist_to_dest / mpg)
            if cur_fuel + EPSILON >= fuel_needed:
                buy_gallons = 0.0
            else:
                buy_gallons = min(tank_capacity_gallons - cur_fuel, fuel_needed - cur_fuel)

            if cur_idx >= 0 and buy_gallons > EPSILON:
                raw_stops.append(
                    {
                        'station': stations[cur_idx],
                        'fuel_on_arrival': cur_fuel,
                        'fuel_purchased': buy_gallons,
                        'fuel_after_purchase': cur_fuel + buy_gallons,
                    }
                )
            break

        # Case 3: Destination not reachable and no cheaper station ahead -> fill full and go to cheapest reachable
        if not reachable:
            raise InfeasibleRouteError(
                f"No reachable fuel station within {max_range_miles:.0f} miles after "
                f"mile {cur_pos:.1f} (destination at {total_distance_miles:.1f} miles)."
            )

        # If we're at virtual origin and couldn't find any cheaper station (impossible since cur_price=999999),
        # or at a real station: fill to tank_capacity_gallons
        buy_gallons = max(0.0, tank_capacity_gallons - cur_fuel)
        if cur_idx >= 0 and buy_gallons > EPSILON:
            raw_stops.append(
                {
                    'station': stations[cur_idx],
                    'fuel_on_arrival': cur_fuel,
                    'fuel_purchased': buy_gallons,
                    'fuel_after_purchase': tank_capacity_gallons,
                }
            )
            cur_fuel = tank_capacity_gallons

        # Choose the cheapest reachable station (tie-break: farthest along route)
        best_next = min(
            reachable,
            key=lambda j: (stations[j].retail_price, -stations[j].route_position_miles),
        )
        seg_dist = max(0.0, stations[best_next].route_position_miles - cur_pos)
        fuel_needed = seg_dist / mpg
        if cur_fuel + EPSILON < fuel_needed:
            raise InfeasibleRouteError(
                f"Insufficient tank capacity to reach next station at mile "
                f"{stations[best_next].route_position_miles:.1f}."
            )

        cur_idx = best_next
        cur_pos = stations[best_next].route_position_miles
        cur_fuel = max(0.0, cur_fuel - fuel_needed)
        cur_price = stations[best_next].retail_price

    raw_stops = _prune_equal_cost_stops(
        raw_stops,
        mpg=mpg,
        tank_capacity_gallons=tank_capacity_gallons,
        initial_fuel_gallons=initial_fuel_gallons,
    )

    # Build final SelectedFuelStop list with accurate inter-stop distances and costs
    selected: list[SelectedFuelStop] = []
    prev_stop_pos = 0.0
    for seq, item in enumerate(raw_stops, start=1):
        st: CandidateStation = item['station']
        purchased = round(item['fuel_purchased'], 4)
        on_arrival = round(item['fuel_on_arrival'], 4)
        after_purchase = round(item['fuel_after_purchase'], 4)
        cost = (Decimal(str(purchased)) * st.retail_price).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP
        )

        selected.append(
            SelectedFuelStop(
                sequence=seq,
                station_id=st.station_id,
                opis_truckstop_id=st.opis_truckstop_id,
                truckstop_name=st.truckstop_name,
                address=st.address,
                city=st.city,
                state=st.state,
                latitude=st.latitude,
                longitude=st.longitude,
                retail_price_per_gallon=st.retail_price,
                distance_from_origin_miles=round(st.route_position_miles, 2),
                distance_from_previous_stop_miles=round(
                    max(0.0, st.route_position_miles - prev_stop_pos), 2
                ),
                lateral_distance_miles=round(st.lateral_distance_miles, 2),
                fuel_remaining_on_arrival_gallons=on_arrival,
                fuel_purchased_gallons=purchased,
                fuel_remaining_after_purchase_gallons=after_purchase,
                stop_cost_usd=cost,
                geocoding_precision=st.geocoding_precision,
                geocoding_source=st.geocoding_source,
            )
        )
        prev_stop_pos = st.route_position_miles

    return selected

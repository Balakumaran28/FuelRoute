"""Independent fuel consumption and expenditure calculation module."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Sequence

from routing.services.optimizer import SelectedFuelStop


@dataclass(frozen=True)
class FuelSummary:
    """Fuel conservation and financial summary for a journey."""

    total_distance_miles: float
    total_fuel_consumed_gallons: float
    initial_fuel_gallons: float
    initial_fuel_used_gallons: float
    fuel_purchased_gallons: float
    fuel_remaining_gallons: float
    total_en_route_fuel_cost_usd: Decimal


def calculate_fuel_summary(
    route_distance_miles: float,
    selected_stops: Sequence[SelectedFuelStop],
    *,
    mpg: float = 10.0,
    initial_fuel_gallons: float = 50.0,
) -> FuelSummary:
    """
    Calculate fuel consumption, remaining fuel, and en-route expenditure.

    Conservation invariant:
        initial_fuel_gallons + fuel_purchased_gallons - total_fuel_consumed_gallons
        == fuel_remaining_gallons

    Initial tank fuel was purchased before the journey and is excluded from
    `total_en_route_fuel_cost_usd`.
    """
    total_consumed = route_distance_miles / mpg
    purchased = sum(stop.fuel_purchased_gallons for stop in selected_stops)
    remaining = max(0.0, initial_fuel_gallons + purchased - total_consumed)

    # Portion of the initial 50-gallon tank that was net-used by journey end
    initial_used = max(0.0, min(initial_fuel_gallons, total_consumed - purchased))

    total_cost = sum(
        (stop.stop_cost_usd for stop in selected_stops),
        Decimal('0.00'),
    ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    return FuelSummary(
        total_distance_miles=round(route_distance_miles, 2),
        total_fuel_consumed_gallons=round(total_consumed, 4),
        initial_fuel_gallons=round(initial_fuel_gallons, 4),
        initial_fuel_used_gallons=round(initial_used, 4),
        fuel_purchased_gallons=round(purchased, 4),
        fuel_remaining_gallons=round(remaining, 4),
        total_en_route_fuel_cost_usd=total_cost,
    )

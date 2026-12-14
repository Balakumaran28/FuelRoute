from decimal import Decimal
import itertools

from django.test import TestCase

from routing.services.exceptions import InfeasibleRouteError
from routing.services.fuel_calculator import calculate_fuel_summary
from routing.services.geospatial import CandidateStation
from routing.services.optimizer import optimize_refueling_stops


def _cand(opis_id: int, pos_miles: float, price: str, lateral: float = 0.5) -> CandidateStation:
    return CandidateStation(
        station_id=opis_id,
        opis_truckstop_id=opis_id,
        truckstop_name=f'Stop {opis_id}',
        address='I-80',
        city='City',
        state='IA',
        latitude=41.5,
        longitude=-93.5,
        retail_price=Decimal(price),
        route_position_miles=pos_miles,
        lateral_distance_miles=lateral,
    )


def _independent_dp_min_cost(
    stations: list[CandidateStation],
    total_distance: float,
    max_range: float = 500.0,
    mpg: float = 10.0,
    tank_cap: float = 50.0,
) -> float:
    """
    Independent discrete-mile DP solver (1-mile / 0.1-gallon granularity on integer-mile
    synthetic test cases) to verify optimality of the greedy algorithm.
    """
    # All positions in test cases are multiples of 10 miles -> 1 gallon steps
    # State: at node i with fuel f (in tenths of gallon), min cost to reach dest
    # Using exact breakpoint DP: optimal purchases only ever leave 0 fuel on arrival
    # at a cheaper station or full tank (50 gal) when departing a local minimum.
    nodes = [(0.0, float('inf'))] + [
        (s.route_position_miles, float(s.retail_price)) for s in stations
    ] + [(total_distance, 0.0)]
    m = len(nodes)

    # Memoized recursion over (node_idx, fuel_tenths)
    from functools import lru_cache

    @lru_cache(maxsize=None)
    def dp(i: int, fuel_tenths: int) -> float:
        if i == m - 1:
            return 0.0
        pos_i, price_i = nodes[i]
        best = float('inf')
        for j in range(i + 1, m):
            pos_j, _ = nodes[j]
            dist = pos_j - pos_i
            if dist > max_range + 1e-9:
                break
            need_tenths = round(dist / mpg * 10)
            if i == 0:
                if fuel_tenths >= need_tenths:
                    best = min(best, dp(j, fuel_tenths - need_tenths))
            else:
                # Try buying exact amount to arrive at j with 0, OR filling to 500 tenths
                candidates_buy = []
                if fuel_tenths >= need_tenths:
                    candidates_buy.append(0)
                else:
                    candidates_buy.append(need_tenths - fuel_tenths)
                candidates_buy.append(round(tank_cap * 10) - fuel_tenths)
                for buy in candidates_buy:
                    if buy < 0 or fuel_tenths + buy > round(tank_cap * 10):
                        continue
                    after = fuel_tenths + buy
                    if after >= need_tenths:
                        cost = (buy / 10.0) * price_i + dp(j, after - need_tenths)
                        if cost < best:
                            best = cost
        return best

    return round(dp(0, round(tank_cap * 10)), 2)


class OptimizerTests(TestCase):
    def test_short_journey_under_500_miles_needs_no_stops(self):
        stops = optimize_refueling_stops([_cand(1, 200.0, '3.00')], 350.0)
        self.assertEqual(stops, [])
        summary = calculate_fuel_summary(350.0, stops)
        self.assertEqual(summary.total_fuel_consumed_gallons, 35.0)
        self.assertEqual(summary.fuel_purchased_gallons, 0.0)
        self.assertEqual(summary.fuel_remaining_gallons, 15.0)
        self.assertEqual(summary.total_en_route_fuel_cost_usd, Decimal('0.00'))

    def test_exact_500_miles_needs_no_stops(self):
        stops = optimize_refueling_stops([_cand(1, 250.0, '3.00')], 500.0)
        self.assertEqual(stops, [])
        summary = calculate_fuel_summary(500.0, stops)
        self.assertEqual(summary.fuel_remaining_gallons, 0.0)
        self.assertEqual(summary.total_en_route_fuel_cost_usd, Decimal('0.00'))

    def test_slightly_over_500_miles_partial_refuel(self):
        # 520 miles: needs 52 gal total, starts with 50 gal -> buys exactly 2 gal
        stops = optimize_refueling_stops([_cand(1, 400.0, '3.50')], 520.0)
        self.assertEqual(len(stops), 1)
        self.assertAlmostEqual(stops[0].fuel_remaining_on_arrival_gallons, 10.0, places=3)
        self.assertAlmostEqual(stops[0].fuel_purchased_gallons, 2.0, places=3)
        self.assertEqual(stops[0].stop_cost_usd, Decimal('7.00'))
        summary = calculate_fuel_summary(520.0, stops)
        self.assertAlmostEqual(summary.fuel_remaining_gallons, 0.0, places=3)

    def test_cheaper_station_ahead_buys_only_enough_to_reach_it(self):
        # 800-mile route. Stop 1 at 200 mi ($4.00), Stop 2 at 400 mi ($3.00).
        # Origin can reach Stop 2 directly with 50 gal -> skips Stop 1, buys 30 gal at Stop 2 ($90.00).
        cands = [_cand(1, 200.0, '4.00'), _cand(2, 400.0, '3.00')]
        stops = optimize_refueling_stops(cands, 800.0)
        self.assertEqual([s.opis_truckstop_id for s in stops], [2])
        self.assertAlmostEqual(stops[0].fuel_purchased_gallons, 30.0, places=3)
        self.assertEqual(stops[0].stop_cost_usd, Decimal('90.00'))

    def test_no_cheaper_station_ahead_fills_full_tank(self):
        # 900-mile route: Stop 1 at 200 mi ($3.00), Stop 2 at 600 mi ($3.80).
        # At Stop 1 (200 mi), Stop 2 (600 mi) is within 500 mi and MORE expensive.
        # Optimal: fill full (50 gal) at Stop 1 (buy 20 gal @ $3.00 = $60.00),
        # arrive at Stop 2 with 10 gal, buy 20 gal? No: 900 - 600 = 300 mi = 30 gal needed.
        # Arrive at Stop 2 with 50 - 40 = 10 gal, buy 20 gal @ $3.80 = $76.00. Total = $136.00.
        cands = [_cand(1, 200.0, '3.00'), _cand(2, 600.0, '3.80')]
        stops = optimize_refueling_stops(cands, 900.0)
        self.assertEqual([s.opis_truckstop_id for s in stops], [1, 2])
        self.assertAlmostEqual(stops[0].fuel_purchased_gallons, 20.0, places=3)
        self.assertAlmostEqual(stops[1].fuel_purchased_gallons, 20.0, places=3)
        summary = calculate_fuel_summary(900.0, stops)
        self.assertEqual(summary.total_en_route_fuel_cost_usd, Decimal('136.00'))

    def test_matches_independent_dp_solver_on_complex_multi_stop(self):
        cands = [
            _cand(1, 150.0, '3.40'),
            _cand(2, 300.0, '3.10'),
            _cand(3, 480.0, '3.60'),
            _cand(4, 700.0, '3.20'),
            _cand(5, 950.0, '2.90'),
            _cand(6, 1150.0, '3.50'),
        ]
        total_dist = 1350.0
        stops = optimize_refueling_stops(cands, total_dist)
        summary = calculate_fuel_summary(total_dist, stops)
        dp_cost = _independent_dp_min_cost(cands, total_dist)
        self.assertAlmostEqual(float(summary.total_en_route_fuel_cost_usd), dp_cost, places=2)

        # Verify tank capacity and conservation invariants at every stop
        for s in stops:
            self.assertGreaterEqual(s.fuel_remaining_on_arrival_gallons, -1e-6)
            self.assertLessEqual(s.fuel_remaining_after_purchase_gallons, 50.0 + 1e-6)
        self.assertAlmostEqual(
            50.0 + summary.fuel_purchased_gallons - summary.total_fuel_consumed_gallons,
            summary.fuel_remaining_gallons,
            places=3,
        )

    def test_matches_independent_dp_solver_across_random_profiles(self):
        import random
        rng = random.Random(42)
        for trial in range(20):
            num_stations = rng.randint(4, 12)
            # Ensure feasible spacing (step 50 to 400 miles, multiples of 10)
            pos = 0.0
            cands = []
            for idx in range(1, num_stations + 1):
                pos += rng.choice([50.0, 100.0, 150.0, 200.0, 250.0, 300.0, 350.0, 400.0])
                price = f"{rng.uniform(2.50, 4.99):.2f}"
                cands.append(_cand(idx, pos, price))
            total_dist = pos + rng.choice([50.0, 150.0, 300.0, 450.0])

            stops = optimize_refueling_stops(cands, total_dist)
            summary = calculate_fuel_summary(total_dist, stops)
            dp_cost = _independent_dp_min_cost(cands, total_dist)
            self.assertAlmostEqual(
                float(summary.total_en_route_fuel_cost_usd),
                dp_cost,
                places=2,
                msg=f"Mismatch on trial {trial}",
            )
            self.assertAlmostEqual(
                50.0 + summary.fuel_purchased_gallons - summary.total_fuel_consumed_gallons,
                summary.fuel_remaining_gallons,
                places=3,
            )

    def test_infeasible_no_stations_raises(self):
        with self.assertRaises(InfeasibleRouteError):
            optimize_refueling_stops([], 600.0)

    def test_infeasible_gap_over_500_miles_raises(self):
        # Gap from mile 200 to mile 750 is 550 miles > 500 miles
        cands = [_cand(1, 200.0, '3.00'), _cand(2, 750.0, '3.00')]
        with self.assertRaises(InfeasibleRouteError):
            optimize_refueling_stops(cands, 1000.0)

    def test_ny_chicago_equal_cost_stops_prefers_fewer_stops(self):
        # Regression test: two nearby stations (3.69 miles apart) with equal price
        # before an expensive downstream station should collapse into 1 stop, not 2,
        # achieving identical minimum expenditure with fewer stops.
        cands = [
            _cand(62790, 10.0, '3.099'),
            _cand(61308, 20.0, '3.099'),
            _cand(2196, 420.0, '3.316'),
        ]
        total_dist = 790.0
        stops = optimize_refueling_stops(cands, total_dist)
        summary = calculate_fuel_summary(total_dist, stops)
        dp_cost = _independent_dp_min_cost(cands, total_dist)

        self.assertAlmostEqual(float(summary.total_en_route_fuel_cost_usd), dp_cost, places=2)
        self.assertEqual(len(stops), 2)
        self.assertEqual([s.opis_truckstop_id for s in stops], [61308, 2196])

    def test_genuinely_cheaper_stop_is_not_discarded(self):
        # Stop 2 ($3.199 at mile 20) saves $0.12 over Stop 3 ($3.316 at mile 420)
        # for the 1.0 gal burned between mile 10 and mile 20, so all 3 stops are kept.
        cands = [
            _cand(62790, 10.0, '3.099'),
            _cand(61308, 20.0, '3.199'),
            _cand(2196, 420.0, '3.316'),
        ]
        total_dist = 790.0
        stops = optimize_refueling_stops(cands, total_dist)
        summary = calculate_fuel_summary(total_dist, stops)
        dp_cost = _independent_dp_min_cost(cands, total_dist)

        self.assertAlmostEqual(float(summary.total_en_route_fuel_cost_usd), dp_cost, places=2)
        self.assertEqual(len(stops), 3)

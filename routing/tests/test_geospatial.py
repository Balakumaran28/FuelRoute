from decimal import Decimal

from django.test import TestCase

from routing.models import FuelStation
from routing.services.geospatial import (
    compute_cumulative_distances,
    find_corridor_stations,
    haversine_miles,
)


class GeospatialTests(TestCase):
    def setUp(self):
        # Simple East-West route along lat 40.0 from lon -80.0 to -75.0 (~265 miles)
        self.route_coords = [
            (40.0, -80.0),
            (40.0, -78.0),
            (40.0, -75.0),
        ]

    def _make_station(self, opis_id: int, lat: float, lon: float, price: str = '3.50'):
        return FuelStation.objects.create(
            opis_truckstop_id=opis_id,
            truckstop_name=f'Station {opis_id}',
            address='I-80',
            city='Test',
            state='PA',
            retail_price=Decimal(price),
            latitude=lat,
            longitude=lon,
            geocoding_status=FuelStation.GeocodingStatus.SUCCESS,
            geocoding_source='test',
            geocoding_precision=FuelStation.GeocodingPrecision.EXACT_ADDRESS,
        )

    def test_cumulative_distances_haversine(self):
        cum = compute_cumulative_distances(self.route_coords)
        self.assertEqual(len(cum), 3)
        self.assertEqual(cum[0], 0.0)
        d01 = haversine_miles(40.0, -80.0, 40.0, -78.0)
        d12 = haversine_miles(40.0, -78.0, 40.0, -75.0)
        self.assertAlmostEqual(cum[1], d01, places=4)
        self.assertAlmostEqual(cum[2], d01 + d12, places=4)

    def test_station_on_route_inside_and_outside_corridor(self):
        # Directly on route at lon -78.0
        s_on = self._make_station(1, 40.0, -78.0)
        # ~6.9 miles north of route (0.1 deg lat ~ 6.9 mi)
        s_inside = self._make_station(2, 40.1, -77.0)
        # ~34.5 miles north of route (0.5 deg lat ~ 34.5 mi) -> outside 10-mi corridor
        s_outside = self._make_station(3, 40.5, -77.0)
        # Near start endpoint
        s_start = self._make_station(4, 40.02, -80.0)
        # Near end endpoint
        s_end = self._make_station(5, 39.98, -75.0)

        candidates = find_corridor_stations(
            self.route_coords,
            corridor_miles=10.0,
            stations=[s_on, s_inside, s_outside, s_start, s_end],
        )
        ids = [c.opis_truckstop_id for c in candidates]
        self.assertIn(1, ids)
        self.assertIn(2, ids)
        self.assertIn(4, ids)
        self.assertIn(5, ids)
        self.assertNotIn(3, ids)

        # Verify sorted by route_position_miles
        positions = [c.route_position_miles for c in candidates]
        self.assertEqual(positions, sorted(positions))

        c_on = next(c for c in candidates if c.opis_truckstop_id == 1)
        self.assertAlmostEqual(c_on.lateral_distance_miles, 0.0, places=3)

    def test_multi_segment_l_shaped_route_and_duplicate_coords(self):
        l_route = [
            (40.0, -80.0),
            (40.0, -78.0),
            (42.0, -78.0),
        ]
        s1 = self._make_station(10, 41.0, -78.01)
        s2 = self._make_station(11, 40.01, -79.0)
        # Duplicate coordinate for same OPIS ID should not appear twice
        candidates = find_corridor_stations(
            l_route,
            corridor_miles=10.0,
            stations=[s1, s1, s2],
        )
        self.assertEqual([c.opis_truckstop_id for c in candidates], [11, 10])

    def test_canadian_stations_excluded_from_db_corridor_query(self):
        FuelStation.objects.create(
            opis_truckstop_id=9991,
            truckstop_name='CANADIAN STOP',
            address='HWY 1',
            city='Windsor',
            state='ON',
            retail_price=Decimal('3.50'),
            latitude=40.0,
            longitude=-78.0,
            geocoding_status=FuelStation.GeocodingStatus.SUCCESS,
            geocoding_source='test',
        )
        FuelStation.objects.create(
            opis_truckstop_id=9992,
            truckstop_name='US STOP',
            address='I-80',
            city='Test',
            state='PA',
            retail_price=Decimal('3.50'),
            latitude=40.0,
            longitude=-78.0,
            geocoding_status=FuelStation.GeocodingStatus.SUCCESS,
            geocoding_source='test',
            geocoding_precision=FuelStation.GeocodingPrecision.EXACT_ADDRESS,
        )
        candidates = find_corridor_stations(self.route_coords, corridor_miles=10.0)
        ids = [c.opis_truckstop_id for c in candidates]
        self.assertIn(9992, ids)
        self.assertNotIn(9991, ids)

    def test_city_centroid_and_unverified_stations_excluded_from_corridor_query(self):
        FuelStation.objects.create(
            opis_truckstop_id=9993,
            truckstop_name='CENTROID STOP',
            address='I-80',
            city='Test',
            state='PA',
            retail_price=Decimal('2.99'),
            latitude=40.0,
            longitude=-78.0,
            geocoding_status=FuelStation.GeocodingStatus.SUCCESS,
            geocoding_source='nominatim_city',
            geocoding_precision=FuelStation.GeocodingPrecision.CITY_CENTROID,
        )
        FuelStation.objects.create(
            opis_truckstop_id=9994,
            truckstop_name='VERIFIED POI STOP',
            address='I-80',
            city='Test',
            state='PA',
            retail_price=Decimal('3.50'),
            latitude=40.0,
            longitude=-78.0,
            geocoding_status=FuelStation.GeocodingStatus.SUCCESS,
            geocoding_source='nominatim_poi',
            geocoding_precision=FuelStation.GeocodingPrecision.VERIFIED_POI,
        )
        candidates = find_corridor_stations(self.route_coords, corridor_miles=10.0)
        ids = [c.opis_truckstop_id for c in candidates]
        self.assertIn(9994, ids)
        self.assertNotIn(9993, ids)

from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
import requests as req_lib
from rest_framework.test import APIClient

from routing.models import FuelStation


class RouteOptimizeAPITests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        FuelStation.objects.create(
            opis_truckstop_id=9001,
            truckstop_name='MIDWAY TRUCKSTOP',
            address='I-80 EXIT 50',
            city='Midway',
            state='PA',
            retail_price=Decimal('3.25000'),
            latitude=40.0,
            longitude=-74.0,
            geocoding_status=FuelStation.GeocodingStatus.SUCCESS,
            geocoding_source='census_geocoder',
            geocoding_precision=FuelStation.GeocodingPrecision.EXACT_ADDRESS,
        )

    def _mock_http_get(self, osrm_mode: str = 'ok', nominatim_timeout: bool = False):
        def _side_effect(url, params=None, headers=None, timeout=None):
            if 'nominatim' in url:
                if nominatim_timeout:
                    raise req_lib.Timeout('timed out')
                q = (params or {}).get('q', '').lower()

                class NomResp:
                    status_code = 200

                    def raise_for_status(self):
                        pass

                    def json(self):
                        if 'new york' in q:
                            return [{
                                'lat': '40.0',
                                'lon': '-80.0',
                                'display_name': 'New York, USA',
                                'address': {'country_code': 'us'},
                            }]
                        if 'chicago' in q:
                            return [{
                                'lat': '40.0',
                                'lon': '-67.0',
                                'display_name': 'Chicago, IL, USA',
                                'address': {'country_code': 'us'},
                            }]
                        return []

                return NomResp()

            class OsrmResp:
                status_code = 200

                def raise_for_status(self):
                    pass

                def json(self):
                    if osrm_mode == 'no_route':
                        return {'code': 'NoRoute', 'routes': []}
                    return {
                        'code': 'Ok',
                        'routes': [{
                            'distance': 1110447.36,
                            'duration': 36000.0,
                            'geometry': {
                                'type': 'LineString',
                                'coordinates': [
                                    [-80.0, 40.0],
                                    [-74.0, 40.0],
                                    [-67.0, 40.0],
                                ],
                            },
                        }],
                    }

            return OsrmResp()

        return _side_effect

    def test_valid_route_miss_then_cache_hit(self):
        with self.settings(NOMINATIM_MIN_INTERVAL_SECONDS=0.0), \
             patch('requests.get', side_effect=self._mock_http_get()):
            resp1 = self.client.post(
                '/api/v1/route/optimize/',
                {'origin': 'New York, NY', 'destination': 'Chicago, IL'},
                format='json',
            )
            self.assertEqual(resp1.status_code, 200)
            body1 = resp1.json()
            self.assertTrue(body1['success'])
            self.assertEqual(body1['performance']['geocoding_api_calls'], 2)
            self.assertEqual(body1['performance']['routing_api_calls'], 1)
            self.assertFalse(body1['performance']['cache_hit'])
            self.assertEqual(len(body1['fuel_stops']), 1)
            self.assertAlmostEqual(body1['fuel_summary']['fuel_purchased_gallons'], 19.0, places=2)
            self.assertAlmostEqual(body1['fuel_summary']['total_en_route_fuel_cost_usd'], 61.75, places=2)

            resp2 = self.client.post(
                '/api/v1/route/optimize/',
                {'origin': 'New York, NY', 'destination': 'Chicago, IL'},
                format='json',
            )
            self.assertEqual(resp2.status_code, 200)
            body2 = resp2.json()
            self.assertEqual(body2['performance']['geocoding_api_calls'], 0)
            self.assertEqual(body2['performance']['routing_api_calls'], 0)
            self.assertTrue(body2['performance']['cache_hit'])

    def test_missing_fields_and_same_location_return_400(self):
        r1 = self.client.post('/api/v1/route/optimize/', {'origin': 'New York, NY'}, format='json')
        self.assertEqual(r1.status_code, 400)

        r2 = self.client.post('/api/v1/route/optimize/', {'destination': 'Chicago, IL'}, format='json')
        self.assertEqual(r2.status_code, 400)

        r3 = self.client.post(
            '/api/v1/route/optimize/',
            {'origin': 'New York, NY', 'destination': 'New York, NY'},
            format='json',
        )
        self.assertEqual(r3.status_code, 400)

    def test_non_us_or_unknown_location_returns_404(self):
        with self.settings(NOMINATIM_MIN_INTERVAL_SECONDS=0.0), \
             patch('requests.get', side_effect=self._mock_http_get()):
            resp = self.client.post(
                '/api/v1/route/optimize/',
                {'origin': 'Toronto, ON', 'destination': 'Chicago, IL'},
                format='json',
            )
            self.assertEqual(resp.status_code, 404)

    def test_osrm_no_route_returns_404(self):
        with self.settings(NOMINATIM_MIN_INTERVAL_SECONDS=0.0), \
             patch('requests.get', side_effect=self._mock_http_get(osrm_mode='no_route')):
            resp = self.client.post(
                '/api/v1/route/optimize/',
                {'origin': 'New York, NY', 'destination': 'Chicago, IL'},
                format='json',
            )
            self.assertEqual(resp.status_code, 404)

    def test_external_timeout_returns_502(self):
        with self.settings(NOMINATIM_MIN_INTERVAL_SECONDS=0.0), \
             patch('requests.get', side_effect=self._mock_http_get(nominatim_timeout=True)):
            resp = self.client.post(
                '/api/v1/route/optimize/',
                {'origin': 'New York, NY', 'destination': 'Chicago, IL'},
                format='json',
            )
            self.assertEqual(resp.status_code, 502)

    def test_infeasible_no_candidate_stations_returns_422(self):
        FuelStation.objects.all().delete()
        with self.settings(NOMINATIM_MIN_INTERVAL_SECONDS=0.0), \
             patch('requests.get', side_effect=self._mock_http_get()):
            resp = self.client.post(
                '/api/v1/route/optimize/',
                {'origin': 'New York, NY', 'destination': 'Chicago, IL'},
                format='json',
            )
            self.assertEqual(resp.status_code, 422)

    def test_health_and_map_endpoints(self):
        h = self.client.get('/api/v1/health/')
        self.assertEqual(h.status_code, 200)
        self.assertEqual(h.json()['status'], 'ok')

        page = self.client.get('/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'leaflet')
        self.assertContains(page, 'truck-replay-btn')

        sug = self.client.get('/api/v1/locations/suggest/?q=chi')
        self.assertEqual(sug.status_code, 200)
        self.assertIn('Chicago, IL', sug.json()['suggestions'])

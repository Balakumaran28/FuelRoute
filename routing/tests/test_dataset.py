from decimal import Decimal
from pathlib import Path
import tempfile
from unittest.mock import MagicMock, patch

from django.test import TestCase

from routing.models import FuelStation
from routing.services.dataset_importer import import_fuel_stations_from_csv
from routing.services.exceptions import DatasetImportError
from routing.services.station_geocoder import geocode_stations


class DatasetImportTests(TestCase):
    def _write_csv(self, content: str) -> Path:
        tmp = tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False, encoding='utf-8')
        tmp.write(content)
        tmp.close()
        self.addCleanup(lambda: Path(tmp.name).unlink(missing_ok=True))
        return Path(tmp.name)

    def test_valid_csv_import_and_deduplication(self):
        csv_path = self._write_csv(
            'OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n'
            '100,PILOT #1,I-80 EXIT 1,Des Moines,IA,320,3.599\n'
            '100,PILOT #1,I-80 EXIT 1,Des Moines,IA,320,3.399\n'
            '101,LOVES #2,I-90 EXIT 5,Austin,MN,420,3.450\n'
        )
        report = import_fuel_stations_from_csv(csv_path)
        self.assertEqual(report.total_rows, 3)
        self.assertEqual(report.valid_rows, 3)
        self.assertEqual(report.duplicate_rows, 1)
        self.assertEqual(report.unique_stations, 2)
        self.assertEqual(report.created_count, 2)

        st100 = FuelStation.objects.get(opis_truckstop_id=100)
        # Deduplication selects lowest valid retail price for identical station
        self.assertEqual(st100.retail_price, Decimal('3.39900'))

    def test_missing_columns_raises(self):
        csv_path = self._write_csv(
            'OPIS Truckstop ID,Truckstop Name,Address\n'
            '100,PILOT #1,I-80 EXIT 1\n'
        )
        with self.assertRaises(DatasetImportError):
            import_fuel_stations_from_csv(csv_path)

    def test_invalid_prices_and_missing_fields_rejected(self):
        csv_path = self._write_csv(
            'OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n'
            '100,PILOT #1,I-80 EXIT 1,Des Moines,IA,320,-1.50\n'
            '101,PILOT #2,I-80 EXIT 2,Des Moines,IA,320,0\n'
            '102,PILOT #3,I-80 EXIT 3,Des Moines,IA,320,abc\n'
            '103,,I-80 EXIT 4,Des Moines,IA,320,3.29\n'
            '104,VALID STOP,I-80 EXIT 5,Des Moines,IA,320,3.29\n'
        )
        report = import_fuel_stations_from_csv(csv_path)
        self.assertEqual(report.total_rows, 5)
        self.assertEqual(report.valid_rows, 1)
        self.assertEqual(report.rejected_rows, 4)
        self.assertEqual(FuelStation.objects.count(), 1)

    def test_import_idempotency_preserves_geocoding(self):
        csv_path = self._write_csv(
            'OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n'
            '200,TA STOP,I-70 EXIT 10,Columbus,OH,315,3.50\n'
        )
        import_fuel_stations_from_csv(csv_path)
        st = FuelStation.objects.get(opis_truckstop_id=200)
        st.latitude = 39.9612
        st.longitude = -82.9988
        st.geocoding_status = FuelStation.GeocodingStatus.SUCCESS
        st.geocoding_source = 'census_geocoder'
        st.save()

        report2 = import_fuel_stations_from_csv(csv_path)
        self.assertEqual(report2.created_count, 0)
        self.assertEqual(report2.updated_count, 0)
        self.assertEqual(report2.unchanged_count, 1)

        st.refresh_from_db()
        self.assertEqual(st.geocoding_status, FuelStation.GeocodingStatus.SUCCESS)
        self.assertAlmostEqual(st.latitude, 39.9612)

    def test_geocoding_census_and_nominatim_fallback_and_failure(self):
        st_us_1 = FuelStation.objects.create(
            opis_truckstop_id=301,
            truckstop_name='US CENSUS MATCH',
            address='100 Main St',
            city='Columbus',
            state='OH',
            retail_price=Decimal('3.49'),
        )
        st_us_2 = FuelStation.objects.create(
            opis_truckstop_id=302,
            truckstop_name='US HIGHWAY FALLBACK',
            address='I-70 EXIT 10',
            city='Zanesville',
            state='OH',
            retail_price=Decimal('3.39'),
        )
        st_ca = FuelStation.objects.create(
            opis_truckstop_id=303,
            truckstop_name='CANADA STATION',
            address='HWY 1',
            city='Calgary',
            state='AB',
            retail_price=Decimal('4.50'),
        )

        mock_session = MagicMock()
        census_resp = MagicMock()
        census_resp.text = (
            f'"{st_us_1.id}","100 Main St, Columbus, OH, ","Match","Exact",'
            f'"100 MAIN ST, COLUMBUS, OH, 43215","-82.9988,39.9612","123","L"\n'
            f'"{st_us_2.id}","I-70 EXIT 10, Zanesville, OH, ","No_Match"\n'
        )
        census_resp.raise_for_status.return_value = None
        mock_session.post.return_value = census_resp

        nom_resp = MagicMock()
        nom_resp.raise_for_status.return_value = None
        nom_resp.json.return_value = [{'lat': '39.9403', 'lon': '-82.0132'}]
        mock_session.get.return_value = nom_resp

        with self.settings(NOMINATIM_MIN_INTERVAL_SECONDS=0.0):
            report = geocode_stations(session=mock_session)

        self.assertEqual(report.attempted, 3)
        self.assertEqual(report.census_matched, 1)
        self.assertEqual(report.nominatim_matched, 1)
        self.assertEqual(report.skipped_non_us, 1)
        self.assertEqual(report.failed, 1)

        st_us_1.refresh_from_db()
        st_us_2.refresh_from_db()
        st_ca.refresh_from_db()
        self.assertEqual(st_us_1.geocoding_status, FuelStation.GeocodingStatus.SUCCESS)
        self.assertEqual(st_us_1.geocoding_source, 'census_geocoder')
        self.assertEqual(st_us_2.geocoding_status, FuelStation.GeocodingStatus.SUCCESS)
        self.assertEqual(st_us_2.geocoding_source, 'nominatim_city')
        self.assertEqual(st_ca.geocoding_status, FuelStation.GeocodingStatus.FAILED)

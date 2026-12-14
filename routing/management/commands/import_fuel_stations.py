from django.core.management.base import BaseCommand, CommandError

from routing.models import FuelStation
from routing.services.dataset_importer import import_fuel_stations_from_csv
from routing.services.exceptions import DatasetImportError


class Command(BaseCommand):
    help = 'Import and deduplicate fuel stations from a CSV dataset.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--file',
            type=str,
            default='data/fuel-prices-for-be-assessment.csv',
            help='Path to the fuel prices CSV file.',
        )

    def handle(self, *args, **options):
        file_path = options['file']
        try:
            report = import_fuel_stations_from_csv(file_path)
        except DatasetImportError as exc:
            raise CommandError(exc.message) from exc

        total_db = FuelStation.objects.count()
        geocoded_db = FuelStation.objects.filter(
            geocoding_status=FuelStation.GeocodingStatus.SUCCESS
        ).count()
        failed_db = FuelStation.objects.filter(
            geocoding_status=FuelStation.GeocodingStatus.FAILED
        ).count()

        self.stdout.write(self.style.SUCCESS('=== Fuel Station Import Report ==='))
        self.stdout.write(f"Total input rows:                  {report.total_rows}")
        self.stdout.write(f"Valid rows:                        {report.valid_rows}")
        self.stdout.write(f"Rejected rows:                     {report.rejected_rows}")
        self.stdout.write(f"Duplicate records:                 {report.duplicate_rows}")
        self.stdout.write(f"Unique stations imported/synced:   {report.unique_stations}")
        self.stdout.write(f"  Created:                         {report.created_count}")
        self.stdout.write(f"  Updated:                         {report.updated_count}")
        self.stdout.write(f"  Unchanged:                       {report.unchanged_count}")
        self.stdout.write(f"Total stations in DB:              {total_db}")
        self.stdout.write(f"Geocoded stations:                 {geocoded_db}")
        self.stdout.write(f"Failed geocoding records:          {failed_db}")
        self.stdout.write(f"Stations available for routing:    {geocoded_db}")

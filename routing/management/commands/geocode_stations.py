from django.core.management.base import BaseCommand

from routing.models import FuelStation
from routing.services.station_geocoder import geocode_stations


class Command(BaseCommand):
    help = 'Geocode pending fuel stations using US Census Batch Geocoder and Nominatim fallback.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--retry-failed',
            action='store_true',
            help='Retry stations that previously failed geocoding.',
        )
        parser.add_argument(
            '--limit',
            type=int,
            default=None,
            help='Maximum number of stations to process in this run.',
        )
        parser.add_argument(
            '--batch-size',
            type=int,
            default=500,
            help='Batch size for US Census Batch Geocoder.',
        )
        parser.add_argument(
            '--no-nominatim',
            action='store_true',
            help='Disable Nominatim fallback for unmatched Census records.',
        )
        parser.add_argument(
            '--nominatim-limit',
            type=int,
            default=None,
            help='Maximum number of unmatched stations to send to Nominatim.',
        )
        parser.add_argument(
            '--nominatim-only',
            action='store_true',
            help='Skip US Census Batch Geocoder and run Nominatim fallback directly.',
        )
        parser.add_argument(
            '--states',
            type=str,
            default=None,
            help='Comma-separated 2-letter state codes to filter (e.g. PA,OH,CA).',
        )
        parser.add_argument(
            '--verified-only',
            action='store_true',
            help='Reject city-centroid fallbacks; only persist street-address or POI matches.',
        )

    def handle(self, *args, **options):
        states = options['states'].split(',') if options['states'] else None
        report = geocode_stations(
            retry_failed=options['retry_failed'],
            limit=options['limit'],
            batch_size=options['batch_size'],
            use_nominatim_fallback=not options['no_nominatim'],
            allow_city_fallback=not options['verified_only'],
            nominatim_limit=options['nominatim_limit'],
            skip_census=options['nominatim_only'],
            states=states,
        )

        total_db = FuelStation.objects.count()
        geocoded_db = FuelStation.objects.filter(
            geocoding_status=FuelStation.GeocodingStatus.SUCCESS
        ).count()
        failed_db = FuelStation.objects.filter(
            geocoding_status=FuelStation.GeocodingStatus.FAILED
        ).count()
        pending_db = FuelStation.objects.filter(
            geocoding_status=FuelStation.GeocodingStatus.PENDING
        ).count()

        self.stdout.write(self.style.SUCCESS('=== Station Geocoding Report ==='))
        self.stdout.write(f"Attempted this run:                {report.attempted}")
        self.stdout.write(f"  US Census matched:               {report.census_matched}")
        self.stdout.write(f"  Nominatim matched:               {report.nominatim_matched}")
        self.stdout.write(f"  Non-US skipped/failed:           {report.skipped_non_us}")
        self.stdout.write(f"  Failed this run:                 {report.failed}")
        self.stdout.write(f"Total stations in DB:              {total_db}")
        self.stdout.write(f"Geocoded stations (ready):         {geocoded_db}")
        self.stdout.write(f"Failed stations:                   {failed_db}")
        self.stdout.write(f"Pending stations:                  {pending_db}")

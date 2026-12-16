"""API and frontend views for FuelRoute."""

import logging

from django.core.cache import cache
from django.shortcuts import render
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from routing.models import FuelStation
from routing.serializers import RouteOptimizeRequestSerializer
from routing.services.exceptions import FuelRouteError
from routing.services.route_optimizer_service import optimize_journey
from routing.services.station_geocoder import US_STATES

logger = logging.getLogger(__name__)

MAJOR_US_CITIES = (
    'New York, NY', 'Los Angeles, CA', 'Chicago, IL', 'Houston, TX',
    'Phoenix, AZ', 'Philadelphia, PA', 'San Antonio, TX', 'San Diego, CA',
    'Dallas, TX', 'Austin, TX', 'Jacksonville, FL', 'Columbus, OH',
    'Indianapolis, IN', 'Charlotte, NC', 'Seattle, WA', 'Denver, CO',
    'Boston, MA', 'Nashville, TN', 'Detroit, MI', 'Portland, OR',
    'Las Vegas, NV', 'Memphis, TN', 'Louisville, KY', 'Baltimore, MD',
    'Milwaukee, WI', 'Albuquerque, NM', 'Tucson, AZ', 'Sacramento, CA',
    'Kansas City, MO', 'Atlanta, GA', 'Miami, FL', 'Minneapolis, MN',
    'New Orleans, LA', 'Cleveland, OH', 'St. Louis, MO', 'Pittsburgh, PA',
    'Cincinnati, OH', 'Orlando, FL', 'Salt Lake City, UT', 'Omaha, NE',
)


def map_view(request):
    """Render the interactive Leaflet.js route & fuel optimization frontend."""
    return render(request, 'routing/index.html')


class HealthCheckView(APIView):
    """Simple healthcheck endpoint reporting DB and geocoded station readiness."""

    def get(self, request):
        total = FuelStation.objects.count()
        geocoded = FuelStation.objects.filter(
            geocoding_status=FuelStation.GeocodingStatus.SUCCESS
        ).count()
        return Response(
            {
                'status': 'ok',
                'total_stations': total,
                'geocoded_stations': geocoded,
            },
            status=status.HTTP_200_OK,
        )


class LocationSuggestView(APIView):
    """GET /api/v1/locations/suggest/?q=... — Fast US city autofill suggestions."""

    def get(self, request):
        q = str(request.query_params.get('q', '')).strip().lower()
        if len(q) < 2:
            return Response({'suggestions': list(MAJOR_US_CITIES[:8])}, status=status.HTTP_200_OK)

        cities = cache.get('fuelroute:us_cities_index')
        if cities is None:
            db_pairs = (
                FuelStation.objects.filter(state__in=US_STATES)
                .values_list('city', 'state')
                .distinct()
            )
            seen = set(MAJOR_US_CITIES)
            merged = list(MAJOR_US_CITIES)
            for city, st in db_pairs:
                label = f"{city.strip()}, {st.strip()}"
                if label not in seen:
                    seen.add(label)
                    merged.append(label)
            cities = merged
            cache.set('fuelroute:us_cities_index', cities, 3600)

        prefix_matches = [c for c in cities if c.lower().startswith(q)]
        if len(prefix_matches) < 8:
            existing = set(prefix_matches)
            substring_matches = [c for c in cities if q in c.lower() and c not in existing]
            results = (prefix_matches + substring_matches)[:8]
        else:
            results = prefix_matches[:8]

        return Response({'suggestions': results}, status=status.HTTP_200_OK)


class RouteOptimizeView(APIView):
    """POST /api/v1/route/optimize/ — Calculate optimal route and minimum-cost fuel plan."""

    def post(self, request):
        serializer = RouteOptimizeRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {
                    'success': False,
                    'error': {
                        'code': 'invalid_request',
                        'message': 'Invalid request parameters.',
                        'details': serializer.errors,
                    },
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        data = serializer.validated_data
        try:
            result = optimize_journey(
                data['origin'],
                data['destination'],
                corridor_miles=data.get('corridor_miles'),
            )
            return Response(result, status=status.HTTP_200_OK)
        except FuelRouteError as exc:
            return Response(
                {
                    'success': False,
                    'error': {
                        'code': exc.error_code,
                        'message': exc.message,
                        'details': exc.details,
                    },
                },
                status=exc.http_status,
            )
        except Exception:
            logger.exception("Unexpected error during route optimization")
            return Response(
                {
                    'success': False,
                    'error': {
                        'code': 'internal_error',
                        'message': 'An unexpected internal error occurred.',
                    },
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

"""API and frontend views for FuelRoute."""

import logging

from django.shortcuts import render
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from routing.models import FuelStation
from routing.serializers import RouteOptimizeRequestSerializer
from routing.services.exceptions import FuelRouteError
from routing.services.route_optimizer_service import optimize_journey

logger = logging.getLogger(__name__)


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

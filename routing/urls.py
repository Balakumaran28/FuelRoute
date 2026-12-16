from django.urls import path

from routing.views import HealthCheckView, LocationSuggestView, RouteOptimizeView, map_view

urlpatterns = [
    path('', map_view, name='map-home'),
    path('api/v1/health/', HealthCheckView.as_view(), name='api-health'),
    path('api/v1/locations/suggest/', LocationSuggestView.as_view(), name='location-suggest'),
    path('api/v1/route/optimize/', RouteOptimizeView.as_view(), name='route-optimize'),
]

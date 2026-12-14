from django.urls import path

from routing.views import HealthCheckView, RouteOptimizeView, map_view

urlpatterns = [
    path('', map_view, name='map-home'),
    path('api/v1/health/', HealthCheckView.as_view(), name='api-health'),
    path('api/v1/route/optimize/', RouteOptimizeView.as_view(), name='route-optimize'),
]

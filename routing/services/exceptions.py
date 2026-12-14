"""Domain exceptions for FuelRoute services."""


class FuelRouteError(Exception):
    """Base exception for all FuelRoute domain errors."""

    http_status: int = 500
    error_code: str = 'internal_error'

    def __init__(self, message: str, *, error_code: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        if error_code:
            self.error_code = error_code
        self.details = details or {}


class ValidationError(FuelRouteError):
    http_status = 400
    error_code = 'invalid_request'


class DatasetImportError(FuelRouteError):
    http_status = 400
    error_code = 'dataset_import_error'


class LocationNotFoundError(FuelRouteError):
    http_status = 404
    error_code = 'location_not_found'


class RouteNotFoundError(FuelRouteError):
    http_status = 404
    error_code = 'route_not_found'


class InfeasibleRouteError(FuelRouteError):
    http_status = 422
    error_code = 'infeasible_refueling_strategy'


class ExternalServiceError(FuelRouteError):
    http_status = 502
    error_code = 'external_service_error'

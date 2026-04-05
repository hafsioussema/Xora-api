"""
Application-wide custom exceptions.
Each maps to an HTTP status code for clean error handling in routers.
"""


class AppException(Exception):
    """Base exception for the application."""

    def __init__(self, message: str = "An unexpected error occurred", status_code: int = 500):
        self.message = message
        self.status_code = status_code
        super().__init__(self.message)


class NotFoundException(AppException):
    """Resource not found (404)."""

    def __init__(self, resource: str, identifier: str):
        super().__init__(
            message=f"{resource} '{identifier}' not found",
            status_code=404,
        )


class ValidationException(AppException):
    """Validation error (422)."""

    def __init__(self, message: str):
        super().__init__(message=message, status_code=422)


class DuplicateException(AppException):
    """Duplicate resource (409)."""

    def __init__(self, resource: str, identifier: str):
        super().__init__(
            message=f"{resource} '{identifier}' already exists",
            status_code=409,
        )


class ExternalServiceException(AppException):
    """External service error (502)."""

    def __init__(self, service: str, detail: str = ""):
        self.service = service
        self.detail = detail
        super().__init__(
            message="External dependency temporarily unavailable. Please retry shortly.",
            status_code=502,
        )

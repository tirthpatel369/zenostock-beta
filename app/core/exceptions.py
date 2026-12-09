"""Domain-specific exceptions mapped to explicit HTTP responses."""


class IMSException(Exception):
    """Base exception for Inventory Management System domain errors."""

    status_code: int = 400
    error_code: str = "ims_error"

    def __init__(self, message: str, status_code: int | None = None, error_code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code


class AuthenticationError(IMSException):
    status_code = 401
    error_code = "authentication_failed"


class AuthorizationError(IMSException):
    status_code = 403
    error_code = "forbidden"


class NotFoundError(IMSException):
    status_code = 404
    error_code = "not_found"


class ConflictError(IMSException):
    status_code = 409
    error_code = "conflict"


class InsufficientStockError(IMSException):
    status_code = 400
    error_code = "insufficient_stock"


class InvalidStateTransitionError(IMSException):
    status_code = 400
    error_code = "invalid_state_transition"


class ValidationError(IMSException):
    status_code = 422
    error_code = "validation_error"

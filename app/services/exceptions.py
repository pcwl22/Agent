"""Service-layer exceptions.

These exceptions deliberately avoid FastAPI imports so application services can
be tested without an HTTP stack.
"""


class ServiceError(Exception):
    """Base class for application service errors."""


class NotFoundError(ServiceError):
    """Requested domain object does not exist."""


class ValidationError(ServiceError):
    """Request data is structurally valid but violates business constraints."""


class ConflictError(ServiceError):
    """The resource changed after it was loaded."""


class TenantNotProvisionedError(ServiceError):
    """An authenticated credential references an unknown tenant."""

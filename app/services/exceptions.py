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


class ManualFindingLimitError(ValidationError):
    """The report has reached its manual-finding creation quota."""


class ConflictError(ServiceError):
    """The resource changed after it was loaded."""


class ForbiddenError(ServiceError):
    """The authenticated actor may not perform this domain operation."""


class TenantNotProvisionedError(ServiceError):
    """An authenticated credential references an unknown tenant."""


class CapacityError(ServiceError):
    """The service is at its concurrency budget; the caller should retry later."""

    def __init__(
        self,
        message: str = "审查服务繁忙，请稍后重试",
        retry_after_seconds: int = 5,
    ) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class JobCapacityError(CapacityError):
    """The tenant async queue cannot accept another active job."""


class JobAdmissionUnavailableError(ServiceError):
    """Configured admission cannot be enforced by this storage adapter."""

"""Persistence port errors.

Adapters (PostgreSQL, local JSON) raise these errors; routers translate them into
HTTP responses. Defining them outside every concrete store keeps the API and
application-service layers free of `app.postgres_store` / `app.storage` imports.
"""


class StoreError(RuntimeError):
    """Base class for persistence adapter failures."""


class AuditWriteError(StoreError):
    """A compliance audit could not be appended to the governing transaction."""


class JobQueueFull(StoreError):
    """This tenant's persisted queued/running jobs have reached admission capacity."""


class RuleStateConflict(StoreError):
    """Rule runtime state changed concurrently; the caller must reload and retry."""

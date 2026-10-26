"""Persistence ports shared by the API and application-service layers.

Nothing in this package imports a concrete adapter. Adapters implement the
protocols declared here:

- `app.postgres_store.PostgresStore` (production, multi-tenant)
- `app.storage.JsonReportStore` / `InMemoryStore` (local, single-tenant)

The protocols are structural: they are documentation plus conformance tests in
`tests/test_store_ports.py`, not an inheritance requirement. Protocols are kept
to the surface every adapter must provide; adapter-specific extras (cursor
paging, audit-chain verification) live in the extended protocols below.
"""

from typing import Protocol, runtime_checkable

from app.models import AuditLogEntry, ReviewJob, ReviewReport
from app.ports.errors import AuditWriteError, RuleStateConflict, StoreError

__all__ = [
    "AuditStore",
    "AuditWriteError",
    "PagedReportStore",
    "ReportStore",
    "RuleStateConflict",
    "RuleStore",
    "StoreError",
    "TenantStore",
    "VerifiableAuditStore",
    "WorkQueueStore",
]


@runtime_checkable
class TenantStore(Protocol):
    """Root store that can bind itself to one tenant."""

    def for_tenant(self, tenant_id: str) -> "TenantStore": ...

    def close(self) -> None: ...


@runtime_checkable
class AuditStore(Protocol):
    """Append-only audit log shared by every adapter."""

    def add_audit(
        self,
        action: str,
        resource_type: str,
        resource_id: str,
        detail: dict | None = None,
    ) -> None: ...

    def list_audit_logs(self, limit: int = 50) -> list[AuditLogEntry]: ...


@runtime_checkable
class VerifiableAuditStore(AuditStore, Protocol):
    """Audit store backed by a hash chain that can be verified end to end."""

    def verify_audit_chain(self) -> dict: ...


@runtime_checkable
class ReportStore(Protocol):
    """Report read/write surface used by the review and export services."""

    def save_report(self, report: ReviewReport) -> None: ...

    def get_report(self, report_id: str) -> ReviewReport | None: ...

    def list_reports(self) -> list[ReviewReport]: ...

    def delete_report(self, report_id: str) -> bool: ...

    def delete_jobs_for_report(self, report_id: str) -> int: ...


@runtime_checkable
class PagedReportStore(ReportStore, Protocol):
    """Report store that can serve cursor-paginated summary pages."""

    def list_report_summaries(
        self, *, limit: int = 100, cursor: str | None = None
    ) -> dict: ...


@runtime_checkable
class WorkQueueStore(Protocol):
    """Async job queue surface used by the worker and the job routes."""

    def save_job(self, job: ReviewJob) -> None: ...

    def get_job(self, job_id: str) -> ReviewJob | None: ...

    def claim_job(
        self, job_id: str, worker_id: str, lease_seconds: int = 300
    ) -> ReviewJob | None: ...

    def claim_jobs(
        self, limit: int, worker_id: str, lease_seconds: int = 300
    ) -> list[ReviewJob]: ...

    def heartbeat_job(
        self, job_id: str, worker_id: str, lease_seconds: int = 300
    ) -> bool: ...

    def update_job_if_owner(self, job: ReviewJob, worker_id: str) -> bool: ...

    def requeue_job(
        self, job_id: str, additional_attempts: int = 3
    ) -> ReviewJob | None: ...

    def sweep_exhausted_jobs(self) -> int: ...


@runtime_checkable
class RuleStore(Protocol):
    """Runtime rule state and version records."""

    def get_rule_runtime_state(self, scope: str = "default") -> dict | None: ...

    def save_rule_runtime_state(self, *args, **kwargs) -> None: ...

    def get_rule_version_record(self, version_id: str) -> dict | None: ...

    def list_rule_version_records(
        self, *, limit: int = 100, cursor: str | None = None
    ) -> dict: ...

    def save_rule_version_and_activate(self, *args, **kwargs) -> dict: ...

    def delete_rule_version_record(
        self, version_id: str, scope: str = "default"
    ) -> bool: ...

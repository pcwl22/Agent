"""Store access helpers shared by the application-service layer.

These helpers used to live in `app/api_helpers.py`, which imports FastAPI for
HTTP error mapping. Services imported that module for `audit()` and the report /
job accessors, which made the application layer depend on the HTTP layer.

Keeping the non-HTTP helpers here restores the dependency direction:

    routers (HTTP) -> services (use cases) -> ports / adapters (persistence)

This module must not import FastAPI, APIRouter, Depends or UploadFile.
"""

from __future__ import annotations

from typing import Any

from app import api_state
from app.auth import ActorContext
from app.dependencies import get_store
from app.logger import get_logger
from app.models import ReviewJob, ReviewReport
from app.ports.errors import AuditWriteError
from app.request_context import get_request_context
from app.services import dlp

logger = get_logger("api")


def audit(
    action: str,
    resource_type: str,
    resource_id: str,
    detail: dict | None = None,
    store: Any | None = None,
    actor: ActorContext | None = None,
    critical: bool = False,
) -> None:
    """Append an audit event, optionally failing closed for critical events."""
    store = store or get_store()
    record = audit_record(
        action,
        resource_type,
        resource_id,
        detail,
        actor=actor,
    )
    payload = record["detail"]
    try:
        if hasattr(store.views.audit, "add_audit"):
            store.views.audit.add_audit(
                record["action"],
                record["resource_type"],
                record["resource_id"],
                payload,
            )
    except Exception as exc:  # noqa: BLE001
        logger.exception("审计日志写入失败")
        if critical:
            if isinstance(exc, AuditWriteError):
                raise
            raise AuditWriteError("关键审计日志写入失败") from exc


def audit_record(
    action: str,
    resource_type: str,
    resource_id: str,
    detail: dict | None = None,
    *,
    actor: ActorContext | None = None,
) -> dict[str, Any]:
    """Build one redacted audit record for transactional store operations."""
    payload = dict(detail or {})
    request_context = get_request_context()
    if request_context is not None:
        payload.setdefault("request_id", request_context.request_id)
        payload.setdefault("request_method", request_context.method)
        payload.setdefault("request_path", request_context.path)
    if actor is not None:
        payload.update(
            {
                "actor_id": actor.actor_id,
                "actor_roles": sorted(actor.roles),
                "actor_scopes": sorted(actor.scopes),
                "actor_auth_method": actor.auth_method,
                "tenant_id": actor.tenant_id,
                "credential_id": actor.credential_id,
            }
        )
    else:
        payload.setdefault("actor_id", "system:application")
        payload.setdefault("credential_id", "internal")
        payload.setdefault("actor_auth_method", "internal")
    payload = dlp.redact_data(payload)
    return {
        "action": dlp.redact_text(action),
        "resource_type": dlp.redact_text(resource_type),
        "resource_id": dlp.redact_text(resource_id),
        "detail": payload,
        "actor_id": payload.get("actor_id"),
        "credential_id": payload.get("credential_id"),
        "request_id": payload.get("request_id"),
        "request_method": payload.get("request_method"),
        "request_path": payload.get("request_path"),
    }


def save_report(
    report: ReviewReport,
    store: Any | None = None,
    expected_revision: int | None = None,
) -> bool:
    store = store or get_store()
    if expected_revision is not None and hasattr(store.views.reports, "save_report_if_revision"):
        return bool(store.views.reports.save_report_if_revision(report, expected_revision))
    if hasattr(store.views.reports, "save_report"):
        store.views.reports.save_report(report)
    else:
        store.save(report)
    return True


def load_report(report_id: str, store: Any | None = None) -> ReviewReport | None:
    store = store or get_store()
    if hasattr(store.views.reports, "get_report"):
        return store.views.reports.get_report(report_id)
    return store.get(report_id)


def list_stored_reports(store: Any | None = None) -> list[ReviewReport]:
    store = store or get_store()
    if hasattr(store.views.reports, "list_reports"):
        return store.views.reports.list_reports()
    return store.list()


def delete_report(report_id: str, store: Any | None = None) -> bool:
    store = store or get_store()
    if hasattr(store.views.reports, "delete_report"):
        return bool(store.views.reports.delete_report(report_id))
    if hasattr(store, "delete"):
        return bool(store.delete(report_id))
    return False


def purge_cached_jobs_for_report(report_id: str) -> None:
    """Drop in-process cached jobs that point at a deleted report."""
    for job_id, job in list(api_state.JOBS.items()):
        if job.report_id == report_id:
            api_state.JOBS.pop(job_id, None)


def delete_jobs_for_report(report_id: str, store: Any | None = None) -> None:
    purge_cached_jobs_for_report(report_id)
    store = store or get_store()
    if hasattr(store.views.reports, "delete_jobs_for_report"):
        store.views.reports.delete_jobs_for_report(report_id)


def save_job(job: ReviewJob, store: Any | None = None) -> None:
    store = store or get_store()
    if hasattr(store.views.jobs, "save_job"):
        store.views.jobs.save_job(job)


def load_job(job_id: str, store: Any | None = None) -> ReviewJob | None:
    store = store or get_store()
    if hasattr(store.views.jobs, "get_job"):
        return store.views.jobs.get_job(job_id)
    return None


def list_jobs(status: str | None = None, store: Any | None = None) -> list[ReviewJob]:
    store = store or get_store()
    if hasattr(store.views.jobs, "list_jobs"):
        return store.views.jobs.list_jobs(status=status)
    return []

"""HTTP-layer helpers for API routers.

The non-HTTP store accessors live in `app.services.store_access`, so application
services do not import this module (and therefore never pull FastAPI into the
service layer). The names below are re-exported for routers and older callers.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from app.dependencies import get_store
from app.models import ReviewReport
from app.services.store_access import (  # noqa: F401  (re-exported for callers)
    audit,
    audit_record,
    delete_jobs_for_report,
    delete_report,
    list_jobs,
    list_stored_reports,
    load_job,
    load_report,
    purge_cached_jobs_for_report,
    save_job,
    save_report,
)

__all__ = [
    "audit",
    "audit_record",
    "delete_jobs_for_report",
    "delete_report",
    "get_report_or_404",
    "list_jobs",
    "list_stored_reports",
    "load_job",
    "load_report",
    "purge_cached_jobs_for_report",
    "save_job",
    "save_report",
    "store_name",
]


def store_name(store: Any | None = None) -> str:
    """Human-readable persistence backend label for the system endpoints."""
    store = store or get_store()
    if callable(getattr(store, "for_tenant", None)):
        return "postgresql"
    return f"json:{getattr(store, 'root', '')}"


def get_report_or_404(report_id: str, store: Any | None = None) -> ReviewReport:
    report = load_report(report_id, store=store)
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在或已过期")
    return report

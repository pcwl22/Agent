"""Shared projections and job lease transitions for local stores."""

from __future__ import annotations
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, TypedDict, NotRequired
from app.models import JobStatus, ReviewJob, ReviewReport


class _PayloadCleanup(TypedDict):
    cleanup_id: str
    payload_path: str
    report_id: str | None
    attempts: int
    next_attempt_at: datetime
    last_error: NotRequired[str]


def _report_summary_row(report: ReviewReport) -> dict[str, Any]:
    """Archive-list projection, mirroring the PostgreSQL ``summary`` column."""
    created_at = report.created_at
    summary = report.summary
    return {
        "report_id": report.report_id,
        "contract_name": report.contract_name,
        "contract_type": report.contract_type,
        "created_at": (
            created_at.isoformat()
            if hasattr(created_at, "isoformat")
            else str(created_at)
        ),
        "summary": (
            summary.model_dump()
            if hasattr(summary, "model_dump")
            else dict(summary or {})
        ),
    }


def _job_is_claimable(job: ReviewJob) -> bool:
    now = datetime.now(timezone.utc)
    if job.attempts >= job.max_attempts:
        return False
    if job.status.value == "queued":
        return job.next_run_at is None or job.next_run_at <= now
    if job.status.value != "running":
        return False
    if job.lease_expires_at is None:
        return True
    return job.lease_expires_at <= now


def _write_json_atomic(path: Path, payload: object) -> None:
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=path.parent,
        delete=False,
        prefix=f".{path.stem}.",
        suffix=".tmp",
    ) as tmp:
        json.dump(payload, tmp, ensure_ascii=False, indent=2)
        tmp_path = Path(tmp.name)
    tmp_path.replace(path)


def _job_lease_is_active(job: ReviewJob, worker_id: str) -> bool:
    return (
        job.status == JobStatus.RUNNING
        and job.lease_owner == worker_id
        and job.lease_expires_at is not None
        and job.lease_expires_at > datetime.now(timezone.utc)
    )


def _mark_job_claimed(job: ReviewJob, worker_id: str, lease_seconds: int) -> None:
    now = datetime.now(timezone.utc)
    job.status = JobStatus.RUNNING
    job.attempts += 1
    job.next_run_at = None
    job.lease_owner = worker_id
    job.lease_expires_at = now + timedelta(seconds=max(1, lease_seconds))
    job.heartbeat_at = now
    job.updated_at = now


def _mark_job_dead_letter(job: ReviewJob, now: datetime | None = None) -> None:
    timestamp = now or datetime.now(timezone.utc)
    job.status = JobStatus.DEAD_LETTER
    job.error = "审查任务多次重试后仍失败"
    job.last_error_code = job.last_error_code or "retry_exhausted"
    job.last_error_at = timestamp
    job.dead_lettered_at = timestamp
    job.lease_owner = None
    job.lease_expires_at = None
    job.updated_at = timestamp


def _mark_job_requeued(job: ReviewJob, additional_attempts: int) -> None:
    now = datetime.now(timezone.utc)
    job.status = JobStatus.QUEUED
    job.max_attempts = job.attempts + max(1, additional_attempts)
    job.next_run_at = now
    job.error = None
    job.dead_lettered_at = None
    job.lease_owner = None
    job.lease_expires_at = None
    job.updated_at = now

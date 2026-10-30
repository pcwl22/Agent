"""Test-only instrumentation mounted into an isolated load worker, never packaged.

Uses the real worker, queue, leases, retries and checkpointed review pipeline.
Only filenames prefixed retry-/dead- inject a TimeoutError before review starts.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time


def validate_scope(project: str, tenants: list[str]) -> None:
    if not re.fullmatch(r"agent-verify-[0-9a-f]{16}", project):
        raise RuntimeError("Load probe requires a generated verification project")
    prefix = "load-" + project.removeprefix("agent-verify-") + "-"
    if not tenants or any(
        not re.fullmatch(
            re.escape(prefix) + r"b[0-9]+-(long|short|retry)(-[0-9]+)?", tenant
        )
        for tenant in tenants
    ):
        raise RuntimeError("Load probe requires generated, isolated tenants")


def should_fail(filename: str, attempt: int) -> bool:
    return filename.startswith("dead-") or (
        filename.startswith("retry-") and attempt == 1
    )


def snapshot() -> int:
    """Read evidence with the runtime role and a tenant-bound view, never bypass RLS."""
    from app.config import settings
    from app.runtime import close_store, get_store

    validate_scope(os.environ.get("VERIFY_LOAD_PROJECT", ""), settings.worker_tenants)
    root = get_store()
    result = {"tenants": {}, "observed_at": datetime.now(timezone.utc).isoformat()}
    try:
        for tenant_id in settings.worker_tenants:
            store = root.for_tenant(tenant_id)
            try:
                with store._connect() as conn, conn.cursor() as cur:
                    cur.execute(
                        "SELECT job_id, status, attempts, report_id, enqueued_at, "
                        "first_started_at, completed_at, cycle_attempts, lease_owner "
                        "FROM review_jobs ORDER BY created_at, job_id"
                    )
                    jobs = [
                        dict(
                            zip(
                                (
                                    "task_id",
                                    "status",
                                    "attempts",
                                    "report_id",
                                    "enqueued_at",
                                    "first_started_at",
                                    "completed_at",
                                    "cycle_attempts",
                                    "lease_owner",
                                ),
                                row,
                            )
                        )
                        for row in cur.fetchall()
                    ]
                    cur.execute("SELECT report_id FROM reports")
                    reports = [row[0] for row in cur.fetchall()]
                    cur.execute(
                        "SELECT action, resource_id, detail FROM audit_logs "
                        "WHERE action IN ('job.succeeded', 'report.create')"
                    )
                    audits = [
                        dict(zip(("action", "resource_id", "detail"), row))
                        for row in cur.fetchall()
                    ]
                result["tenants"][tenant_id] = {
                    "jobs": jobs,
                    "reports": reports,
                    "audits": audits,
                    "queue": store.views.jobs.get_job_queue_snapshot(),
                }
            finally:
                store.close()
        result["files"] = {}
        for category, path in (
            ("contracts", settings.contract_store_dir),
            ("job_payloads", str(Path(settings.report_store_dir) / "job_payloads")),
        ):
            files = [p for p in Path(path).rglob("*") if p.is_file()]
            result["files"][category] = {
                "count": len(files),
                "bytes": sum(p.stat().st_size for p in files),
            }
        print("LOAD_EVIDENCE=" + json.dumps(result, default=str), flush=True)
    finally:
        close_store()
    return 0


def main() -> int:
    from app import worker
    from app.agent import ContractReviewAgent
    from app.config import settings
    from app.services import job_execution

    project = os.environ.get("VERIFY_LOAD_PROJECT", "")
    validate_scope(project, settings.worker_tenants)
    output = Path("/app/data") / os.environ["VERIFY_LOAD_EVENTS"]
    if output.parent != Path("/app/data") or output.suffix != ".jsonl":
        raise RuntimeError("Invalid load event output")
    original_run = job_execution.run_review_job
    original_review = ContractReviewAgent.review_task
    worker_name = os.environ["VERIFY_LOAD_WORKER"]
    delay = float(os.environ.get("VERIFY_LOAD_DELAY", "0"))

    def emit(event):
        event["worker"] = worker_name
        event["observed_at"] = datetime.now(timezone.utc).isoformat()
        with output.open("a", encoding="utf-8") as target:
            target.write(json.dumps(event) + "\n")
            target.flush()
            os.fsync(target.fileno())

    def injected_review(self, task_id, file_path, filename, **kwargs):
        job = kwargs["store"].views.jobs.get_job(task_id)
        if filename.startswith(("retry-", "dead-")):
            job = kwargs["store"].views.jobs.get_job(task_id)
            if should_fail(filename, job.attempts):
                raise TimeoutError("isolated-load-injection")
        report = original_review(self, task_id, file_path, filename, **kwargs)
        emit({"phase": "review_ready", "job_id": task_id, "attempt": job.attempts})
        time.sleep(delay)
        current = kwargs["store"].views.jobs.get_job(task_id)
        if current.attempts != job.attempts or current.lease_owner != job.lease_owner:
            # Exercise both real guarded persistence paths after a live old owner resumes.
            from app.models import JobStatus

            old_owner = job.lease_owner
            job.status = JobStatus.SUCCEEDED
            job.report_id = report.report_id
            jobs = kwargs["store"].views.jobs
            reports = kwargs["store"].views.reports
            transition = jobs.update_job_if_owner(job, old_owner)
            completion = reports.complete_job_with_report_and_audit(
                job, report, old_owner, []
            )
            emit(
                {
                    "phase": "stale_owner",
                    "job_id": task_id,
                    "attempt": job.attempts,
                    "transition_rejected": not transition,
                    "completion_rejected": not completion,
                }
            )
            if transition or completion:
                raise RuntimeError("Stale load worker persisted a result")
        return report

    def recorded_run(
        job_id,
        data,
        filename,
        span_extraction=False,
        review_perspective="neutral",
        store=None,
        agent=None,
        claimed_job=None,
    ):
        if claimed_job is None:
            raise RuntimeError("Load probe requires persisted claimed jobs")
        started = datetime.now(timezone.utc)
        attempt = claimed_job.attempts
        owner = claimed_job.lease_owner
        emit(
            {
                "phase": "started",
                "job_id": job_id,
                "tenant_id": store.tenant_id,
                "attempt": attempt,
                "owner": owner,
                "created_at": claimed_job.created_at.isoformat(),
                "started_at": started.isoformat(),
            }
        )
        try:
            return original_run(
                job_id,
                data,
                filename,
                span_extraction,
                review_perspective,
                store,
                agent,
                claimed_job,
            )
        finally:
            finished = datetime.now(timezone.utc)
            try:
                current = store.views.jobs.get_job(job_id)
            except Exception:
                emit(
                    {
                        "phase": "observation_failed",
                        "job_id": job_id,
                        "attempt": attempt,
                    }
                )
                raise
            event = {
                "phase": "finished",
                "tenant_id": store.tenant_id,
                "job_id": job_id,
                "attempt": attempt,
                "discarded": current.attempts != attempt
                or (current.lease_owner is not None and current.lease_owner != owner),
                "status": current.status.value,
                "error_code": current.last_error_code,
                "created_at": current.created_at.isoformat(),
                "started_at": started.isoformat(),
                "finished_at": finished.isoformat(),
                "duration_ms": (finished - started).total_seconds() * 1000,
                "pool_stats": store._pool.get_stats(),
            }
            emit(event)

    ContractReviewAgent.review_task = injected_review
    job_execution.run_review_job = recorded_run
    try:
        return worker.main()
    finally:
        ContractReviewAgent.review_task = original_review
        job_execution.run_review_job = original_run


if __name__ == "__main__":
    raise SystemExit(snapshot() if sys.argv[1:] == ["--snapshot"] else main())

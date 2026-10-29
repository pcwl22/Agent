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


def validate_scope(project: str, tenants: list[str]) -> None:
    if not re.fullmatch(r"agent-verify-[0-9a-f]{16}", project):
        raise RuntimeError("Load probe requires a generated verification project")
    prefix = "load-" + project.removeprefix("agent-verify-") + "-"
    if not tenants or any(
        not re.fullmatch(re.escape(prefix) + r"b[0-9]+-(long|short|retry)", tenant)
        for tenant in tenants
    ):
        raise RuntimeError("Load probe requires generated, isolated tenants")


def should_fail(filename: str, attempt: int) -> bool:
    return filename.startswith("dead-") or (
        filename.startswith("retry-") and attempt == 1
    )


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

    def injected_review(self, task_id, file_path, filename, **kwargs):
        if filename.startswith(("retry-", "dead-")):
            job = kwargs["store"].views.jobs.get_job(task_id)
            if should_fail(filename, job.attempts):
                raise TimeoutError("isolated-load-injection")
        return original_review(self, task_id, file_path, filename, **kwargs)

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
            current = store.views.jobs.get_job(job_id)
            event = {
                "tenant_id": store.tenant_id,
                "job_id": job_id,
                "attempt": current.attempts,
                "status": current.status.value,
                "error_code": current.last_error_code,
                "created_at": current.created_at.isoformat(),
                "started_at": started.isoformat(),
                "finished_at": finished.isoformat(),
                "duration_ms": (finished - started).total_seconds() * 1000,
            }
            with output.open("a", encoding="utf-8") as target:
                target.write(json.dumps(event) + "\n")

    ContractReviewAgent.review_task = injected_review
    job_execution.run_review_job = recorded_run
    try:
        return worker.main()
    finally:
        ContractReviewAgent.review_task = original_review
        job_execution.run_review_job = original_run


if __name__ == "__main__":
    raise SystemExit(main())

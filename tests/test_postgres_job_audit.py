"""PostgreSQL worker state and audit atomicity contracts."""
from __future__ import annotations

from datetime import datetime, timezone
import os
import uuid

import pytest

from app.models import JobStatus, ReviewJob


@pytest.fixture
def store():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL job audit tests")
    from app.postgres_store import PostgresStore

    value = PostgresStore(database_url)
    try:
        yield value
    finally:
        value.close()


def _claimed_job(store, suffix: str) -> tuple[ReviewJob, str]:
    job_id = f"job-audit-{suffix}-{uuid.uuid4().hex[:10]}"
    worker_id = f"worker-{uuid.uuid4().hex[:8]}"
    store.views.jobs.save_job(ReviewJob(job_id=job_id, status=JobStatus.QUEUED, filename="audit.txt"))
    claimed = store.views.jobs.claim_job(job_id, worker_id, lease_seconds=60)
    assert claimed is not None
    claimed.status = JobStatus.FAILED
    claimed.error = "审查失败，请稍后重试"
    claimed.lease_owner = None
    claimed.lease_expires_at = None
    claimed.updated_at = datetime.now(timezone.utc)
    return claimed, worker_id


def test_worker_failure_state_and_audit_commit_together(store):
    job, worker_id = _claimed_job(store, "commit")
    audit = {
        "action": "job.failed",
        "resource_type": "job",
        "resource_id": job.job_id,
        "detail": {"error_code": "ValueError"},
        "actor_id": "system:worker",
        "credential_id": "internal",
    }

    assert store.views.jobs.update_job_if_owner_with_audit(job, worker_id, audit) is True
    persisted = store.views.jobs.get_job(job.job_id)
    assert persisted.status == JobStatus.FAILED
    assert persisted.completed_at >= persisted.first_started_at
    matching = [
        item
        for item in store.views.audit.list_audit_logs(limit=100)
        if item.action == "job.failed" and item.resource_id == job.job_id
    ]
    assert len(matching) == 1


def test_worker_failure_rolls_back_when_audit_append_fails(store, monkeypatch):
    job, worker_id = _claimed_job(store, "rollback")

    def fail_audit(*_args, **_kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(store, "_append_audit_record_with_cursor", fail_audit)

    with pytest.raises(RuntimeError, match="audit unavailable"):
        store.views.jobs.update_job_if_owner_with_audit(
            job,
            worker_id,
            {
                "action": "job.failed",
                "resource_type": "job",
                "resource_id": job.job_id,
                "detail": {},
            },
        )

    persisted = store.views.jobs.get_job(job.job_id)
    assert persisted is not None
    assert persisted.status == JobStatus.RUNNING
    assert persisted.lease_owner == worker_id
    assert persisted.completed_at is None

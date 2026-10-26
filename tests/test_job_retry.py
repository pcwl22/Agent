"""TDD coverage for retry scheduling, dead-lettering, and idempotency."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from app.models import JobStatus, ReviewJob
from app.config import settings
from app.storage import InMemoryStore
from app.upload_utils import read_job_payload, save_job_payload


def test_retry_delay_is_exponential_and_capped():
    from app.services.job_runtime import calculate_retry_delay

    assert calculate_retry_delay(1, base_seconds=5, max_seconds=60, jitter_ratio=0) == 5
    assert calculate_retry_delay(2, base_seconds=5, max_seconds=60, jitter_ratio=0) == 10
    assert calculate_retry_delay(9, base_seconds=5, max_seconds=60, jitter_ratio=0) == 60


def test_retry_delay_jitter_cannot_exceed_maximum():
    from app.services.job_runtime import calculate_retry_delay

    assert calculate_retry_delay(
        9,
        base_seconds=5,
        max_seconds=60,
        jitter_ratio=1,
        random_value=1,
    ) == 60


def test_future_retry_job_is_not_claimed_until_due():
    store = InMemoryStore()
    job = ReviewJob(
        job_id="job-future-retry",
        status=JobStatus.QUEUED,
        filename="retry.txt",
        next_run_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    store.views.jobs.save_job(job)

    assert store.views.jobs.claim_job(job.job_id, "worker-a", lease_seconds=30) is None
    due = store.views.jobs.get_job(job.job_id)
    assert due is not None
    due.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    store.views.jobs.save_job(due)
    assert store.views.jobs.claim_job(job.job_id, "worker-a", lease_seconds=30) is not None


def test_exhausted_expired_job_is_moved_to_dead_letter():
    store = InMemoryStore()
    job = ReviewJob(
        job_id="job-exhausted",
        status=JobStatus.RUNNING,
        filename="exhausted.txt",
        attempts=3,
        max_attempts=3,
        lease_owner="worker-old",
        lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    store.views.jobs.save_job(job)

    assert store.views.jobs.sweep_exhausted_jobs() == 1
    exhausted = store.views.jobs.get_job(job.job_id)
    assert exhausted is not None
    assert exhausted.status == JobStatus.DEAD_LETTER
    assert exhausted.dead_lettered_at is not None
    audit = store.views.audit.list_audit_logs(limit=10)
    assert audit[0].action == "job.dead_letter"
    assert audit[0].resource_id == job.job_id


def test_inmemory_idempotent_job_creation_replays_and_rejects_conflict():
    store = InMemoryStore()
    original = ReviewJob(job_id="job-idem-1", status=JobStatus.QUEUED, filename="a.txt")
    replay = ReviewJob(job_id="job-idem-2", status=JobStatus.QUEUED, filename="a.txt")

    first, created = store.views.jobs.create_job_idempotently(original, "key-hash", "fingerprint-a")
    second, replay_created = store.views.jobs.create_job_idempotently(replay, "key-hash", "fingerprint-a")

    assert created is True
    assert replay_created is False
    assert second.job_id == first.job_id
    try:
        store.views.jobs.create_job_idempotently(replay, "key-hash", "fingerprint-b")
    except ValueError as exc:
        assert "idempotency" in str(exc)
    else:
        raise AssertionError("conflicting idempotency key must fail")


@pytest.fixture
def postgres_store():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL retry tests")
    from app.postgres_store import PostgresStore

    store = PostgresStore(database_url)
    try:
        yield store
    finally:
        store.close()


def test_postgres_due_claim_and_idempotency(postgres_store):
    suffix = uuid.uuid4().hex[:10]
    job = ReviewJob(
        job_id=f"job-postgres-idempotent-{suffix}",
        status=JobStatus.QUEUED,
        filename="idem.txt",
        next_run_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    first, created = postgres_store.views.jobs.create_job_idempotently(
        job,
        f"postgres-key-hash-{suffix}",
        "postgres-fingerprint",
    )
    replay, replay_created = postgres_store.views.jobs.create_job_idempotently(
        ReviewJob(job_id=f"job-postgres-idempotent-replay-{suffix}", status=JobStatus.QUEUED, filename="idem.txt"),
        f"postgres-key-hash-{suffix}",
        "postgres-fingerprint",
    )
    assert created is True
    assert replay_created is False
    assert replay.job_id == first.job_id
    assert postgres_store.views.jobs.claim_job(first.job_id, "worker-idem", 30) is None
    first.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    postgres_store.views.jobs.save_job(first)
    assert postgres_store.views.jobs.claim_job(first.job_id, "worker-idem", 30) is not None


def test_postgres_job_create_rolls_back_when_atomic_audit_fails(
    postgres_store, monkeypatch
):
    from app.postgres_store import AuditWriteError

    suffix = uuid.uuid4().hex[:10]
    job = ReviewJob(
        job_id=f"job-postgres-audit-{suffix}",
        status=JobStatus.QUEUED,
        filename="audit.txt",
    )
    monkeypatch.setattr(
        postgres_store,
        "_append_audit_record_with_cursor",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AuditWriteError("injected audit failure")
        ),
    )

    with pytest.raises(AuditWriteError, match="injected audit failure"):
        postgres_store.views.jobs.create_job_with_audit(
            job,
            {
                "action": "job.create",
                "resource_type": "job",
                "resource_id": job.job_id,
                "detail": {},
            },
        )

    assert postgres_store.views.jobs.get_job(job.job_id) is None


def test_retryable_failure_requeues_then_moves_to_dead_letter(monkeypatch, tmp_path):
    from app.routers.jobs import run_review_job

    store = InMemoryStore()
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    monkeypatch.setattr(settings, "job_retry_jitter_ratio", 0.0)
    payload = save_job_payload("job-retry-flow", "retry.txt", b"hello")
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-retry-flow",
            status=JobStatus.QUEUED,
            filename="retry.txt",
            payload_path=str(payload),
            max_attempts=2,
        )
    )

    class FailingAgent:
        def review(self, *_args, **_kwargs):
            raise RuntimeError("temporary provider outage")

    run_review_job("job-retry-flow", None, "retry.txt", store=store, agent=FailingAgent())
    retrying = store.views.jobs.get_job("job-retry-flow")
    assert retrying is not None
    assert retrying.status == JobStatus.QUEUED
    assert retrying.attempts == 1
    assert retrying.next_run_at is not None
    assert payload.exists()

    retrying.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    store.views.jobs.save_job(retrying)
    run_review_job("job-retry-flow", None, "retry.txt", store=store, agent=FailingAgent())
    dead = store.views.jobs.get_job("job-retry-flow")
    assert dead is not None
    assert dead.status == JobStatus.DEAD_LETTER
    assert dead.attempts == 2
    assert dead.dead_lettered_at is not None
    assert payload.exists()


def test_non_retryable_failure_is_terminal_and_cleans_payload(monkeypatch, tmp_path):
    from app.routers.jobs import run_review_job

    store = InMemoryStore()
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    payload = save_job_payload("job-non-retry", "bad.txt", b"hello")
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-non-retry",
            status=JobStatus.QUEUED,
            filename="bad.txt",
            payload_path=str(payload),
        )
    )

    class InvalidAgent:
        def review(self, *_args, **_kwargs):
            raise ValueError("invalid deterministic input")

    run_review_job("job-non-retry", None, "bad.txt", store=store, agent=InvalidAgent())
    failed = store.views.jobs.get_job("job-non-retry")
    assert failed is not None
    assert failed.status == JobStatus.FAILED
    assert not payload.exists()


def test_review_job_idempotency_key_replays_and_conflicts(monkeypatch, tmp_path):
    import app.api as api
    from app import dependencies as deps

    store = InMemoryStore()
    monkeypatch.setattr(deps, "_store_override", store)
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    monkeypatch.setattr(settings, "job_run_inline", False)
    monkeypatch.setattr(settings, "app_api_key", "")
    client = TestClient(api.app)
    headers = {"Idempotency-Key": "same-review-request"}

    first = client.post(
        "/review-jobs",
        headers=headers,
        files={"file": ("contract.txt", b"hello", "text/plain")},
    )
    replay = client.post(
        "/review-jobs",
        headers=headers,
        files={"file": ("contract.txt", b"hello", "text/plain")},
    )
    conflict = client.post(
        "/review-jobs",
        headers=headers,
        files={"file": ("contract.txt", b"different", "text/plain")},
    )

    assert first.status_code == 200
    assert replay.status_code == 200
    assert replay.json()["job_id"] == first.json()["job_id"]
    assert conflict.status_code == 409


def test_dead_letter_job_can_be_manually_requeued(monkeypatch, tmp_path):
    import app.api as api
    from app import dependencies as deps

    store = InMemoryStore()
    monkeypatch.setattr(deps, "_store_override", store)
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    monkeypatch.setattr(settings, "app_api_key", "")
    payload = save_job_payload("job-manual-retry", "retry.txt", b"hello")
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-manual-retry",
            status=JobStatus.DEAD_LETTER,
            filename="retry.txt",
            payload_path=str(payload),
            attempts=3,
            max_attempts=3,
            dead_lettered_at=datetime.now(timezone.utc),
        )
    )

    response = TestClient(api.app).post("/review-jobs/job-manual-retry/retry")

    assert response.status_code == 200
    job = ReviewJob.model_validate(response.json())
    assert job.status == JobStatus.QUEUED
    assert job.max_attempts > job.attempts
    assert job.next_run_at is not None


def test_retryable_inline_failure_schedules_retry_timer(monkeypatch, tmp_path):
    """内联模式契约:失败重试必须在进程内排定时器,否则 API 进程没有轮询器,
    被置回 QUEUED 的任务永远不会再执行(用户端永久显示排队中)。"""
    from app.services import job_execution as jobs_module

    store = InMemoryStore()
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    monkeypatch.setattr(settings, "job_retry_jitter_ratio", 0.0)
    monkeypatch.setattr(settings, "job_run_inline", True)

    scheduled: list[tuple[float, object, dict]] = []

    class FakeTimer:
        def __init__(self, interval, function, args=None, kwargs=None):
            self.interval = interval
            self.function = function
            self.kwargs = dict(kwargs or {})
            self.daemon = False
            scheduled.append((interval, function, self.kwargs))

        def start(self):
            return None

    monkeypatch.setattr(jobs_module.threading, "Timer", FakeTimer)

    payload = save_job_payload("job-inline-retry", "retry.txt", b"hello")
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-inline-retry",
            status=JobStatus.QUEUED,
            filename="retry.txt",
            payload_path=str(payload),
            max_attempts=3,
        )
    )

    class FailingAgent:
        def review(self, *_args, **_kwargs):
            raise RuntimeError("temporary provider outage")

    jobs_module.run_review_job(
        "job-inline-retry", None, "retry.txt", store=store, agent=FailingAgent()
    )

    assert len(scheduled) == 1
    interval, function, kwargs = scheduled[0]
    assert function is jobs_module.run_queued_jobs_once
    assert kwargs["store"] is store
    assert interval >= 1.0  # 对齐 claim 的 next_run_at <= now() 判定的缓冲

    # 独立 worker 模式(inline=false)下不排进程内定时器,由 worker 轮询负责
    retried = store.views.jobs.get_job("job-inline-retry")
    assert retried is not None and retried.status == JobStatus.QUEUED
    retried.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    store.views.jobs.save_job(retried)
    monkeypatch.setattr(settings, "job_run_inline", False)
    jobs_module.run_review_job(
        "job-inline-retry", None, "retry.txt", store=store, agent=FailingAgent()
    )
    assert len(scheduled) == 1


def test_directory_payload_is_invalid_and_not_retryable(tmp_path):
    from app.services import job_execution as jobs_module

    with pytest.raises(ValueError, match="不是文件"):
        read_job_payload(tmp_path)
    assert jobs_module._is_retryable_job_error(IsADirectoryError(tmp_path)) is False

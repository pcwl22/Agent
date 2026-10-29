"""Durable timing cycles and queue census across persistence adapters."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import uuid

import pytest

from app.models import JobStatus, ReviewJob
from app.storage import InMemoryStore, JsonReportStore


@pytest.fixture(params=["memory", "json", "postgres"])
def timing_store(request, tmp_path):
    if request.param == "memory":
        yield InMemoryStore()
    elif request.param == "json":
        yield JsonReportStore(tmp_path / "store")
    else:
        database_url = os.getenv("TEST_DATABASE_URL")
        if not database_url:
            pytest.skip("Set TEST_DATABASE_URL to run job timing integration")
        import psycopg
        from app.postgres_store import PostgresStore

        tenant = "timing-" + uuid.uuid4().hex[:12]
        with psycopg.connect(database_url) as conn:
            conn.execute(
                "INSERT INTO tenants (tenant_id, display_name) VALUES (%s, %s)",
                (tenant, tenant),
            )
        owner = PostgresStore(database_url, pool_min_size=1, pool_max_size=4)
        store = owner.for_tenant(tenant)
        try:
            yield store
        finally:
            store.close()
            owner.close()


def queued(job_id="timed", **kwargs):
    return ReviewJob(
        job_id=job_id + "-" + uuid.uuid4().hex[:10],
        status=JobStatus.QUEUED,
        filename="synthetic.txt",
        **kwargs,
    )


def transition(store, job, status, owner):
    job.status = status
    job.lease_owner = None
    job.lease_expires_at = None
    assert store.views.jobs.update_job_if_owner(job, owner)
    return store.views.jobs.get_job(job.job_id)


def test_automatic_retry_preserves_cycle_and_manual_requeue_resets_it(timing_store):
    jobs = timing_store.views.jobs
    original = queued(created_at=datetime.now(timezone.utc) - timedelta(seconds=60))
    jobs.save_job(original)
    first = jobs.claim_job(original.job_id, "first", 60)
    assert first.cycle_attempts == 1
    assert first.enqueued_at == original.created_at
    assert first.first_started_at >= first.enqueued_at
    assert first.completed_at is None
    assert jobs.claim_job(original.job_id, "competitor", 60) is None
    first_start = first.first_started_at
    transition(timing_store, first, JobStatus.QUEUED, "first")
    retried = jobs.claim_job(original.job_id, "second", 60)
    assert retried.cycle_attempts == 2
    assert retried.first_started_at == first_start
    assert retried.enqueued_at == original.created_at
    terminal = transition(timing_store, retried, JobStatus.DEAD_LETTER, "second")
    assert terminal.completed_at >= first_start
    reopened = jobs.requeue_job(original.job_id)
    assert reopened.attempts == 2
    assert reopened.cycle_attempts == 0
    assert reopened.enqueued_at > original.created_at
    assert reopened.first_started_at is reopened.completed_at is None
    claimed = jobs.claim_job(original.job_id, "third", 60)
    assert claimed.attempts == 3 and claimed.cycle_attempts == 1
    assert claimed.enqueued_at == reopened.enqueued_at


def test_concurrent_claims_only_start_one_timing_cycle(timing_store):
    jobs = timing_store.views.jobs
    initial = queued()
    jobs.save_job(initial)
    job_id = initial.job_id
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(lambda owner: jobs.claim_job(job_id, owner, 60), ("a", "b"))
        )
    claims = [job for job in results if job is not None]
    assert len(claims) == 1
    assert jobs.get_job(job_id).cycle_attempts == 1
    forged = claims[0].model_copy(deep=True)
    forged.status = JobStatus.SUCCEEDED
    forged.enqueued_at = datetime.now(timezone.utc)
    forged.first_started_at = None
    assert not jobs.update_job_if_owner(forged, "non-owner")
    assert jobs.get_job(job_id).completed_at is None
    assert jobs.update_job_if_owner(forged, claims[0].lease_owner)
    saved = jobs.get_job(job_id)
    assert saved.first_started_at == claims[0].first_started_at
    assert saved.enqueued_at == claims[0].enqueued_at
    assert saved.cycle_attempts == 1 and saved.completed_at is not None


def test_legacy_retried_job_does_not_invent_first_start_or_cycle(timing_store):
    jobs = timing_store.views.jobs
    initial = queued(attempts=1)
    jobs.save_job(initial)
    claim = jobs.claim_job(initial.job_id, "worker", 60)
    assert claim.cycle_attempts is None
    assert claim.first_started_at is claim.enqueued_at is None
    terminal = transition(timing_store, claim, JobStatus.FAILED, "worker")
    assert terminal.completed_at is not None
    assert terminal.enqueued_at is None


def test_snapshot_distinguishes_eligible_retry_delay_and_expired_leases(timing_store):
    jobs = timing_store.views.jobs
    empty = jobs.get_job_queue_snapshot()
    assert empty["ready"] == empty["deferred"] == empty["oldest_ready_age_seconds"] == 0
    now = datetime.now(timezone.utc)
    jobs.save_job(
        queued(
            "ready",
            created_at=now - timedelta(seconds=60),
            next_run_at=now - timedelta(seconds=20),
        )
    )
    jobs.save_job(queued("later", next_run_at=now + timedelta(minutes=5)))
    jobs.save_job(queued("exhausted", attempts=3, max_attempts=3))
    for name, seconds in (("active", 60), ("expired", -5)):
        jobs.save_job(
            ReviewJob(
                job_id=name + "-" + uuid.uuid4().hex[:10],
                filename="synthetic.txt",
                status=JobStatus.RUNNING,
                attempts=1,
                lease_owner="worker",
                lease_expires_at=now + timedelta(seconds=seconds),
            )
        )
    snapshot = jobs.get_job_queue_snapshot()
    assert snapshot["queued"] == 3 and snapshot["running"] == 2
    assert snapshot["ready"] == 2 and snapshot["deferred"] == 1
    assert snapshot["active_running"] == snapshot["expired_running"] == 1
    assert 20 <= snapshot["oldest_ready_age_seconds"] < 30
    assert now.timestamp() <= snapshot["observed_at"]


def test_exhausted_lease_sweep_persists_terminal_time(timing_store):
    jobs = timing_store.views.jobs
    now = datetime.now(timezone.utc)
    job_id = "exhausted-" + uuid.uuid4().hex[:10]
    jobs.save_job(
        ReviewJob(
            job_id=job_id,
            filename="synthetic.txt",
            status=JobStatus.RUNNING,
            attempts=3,
            max_attempts=3,
            lease_expires_at=now - timedelta(seconds=1),
        )
    )
    assert jobs.sweep_exhausted_jobs() == 1
    terminal = jobs.get_job(job_id)
    assert terminal.status == JobStatus.DEAD_LETTER
    assert terminal.completed_at is not None
    assert jobs.get_job_queue_snapshot()["dead_letter"] == 1


def test_json_recreated_adapter_keeps_timing_through_lease_reclaim(tmp_path):
    store = JsonReportStore(tmp_path / "durable")
    initial = queued()
    store.views.jobs.save_job(initial)
    first = store.views.jobs.claim_job(initial.job_id, "before-restart", 60)
    first.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    store.views.jobs.save_job(first)
    restarted = JsonReportStore(tmp_path / "durable")
    recovered = restarted.views.jobs.claim_job(initial.job_id, "after-restart", 60)
    assert recovered.cycle_attempts == 2
    assert recovered.first_started_at == first.first_started_at
    assert recovered.enqueued_at == first.enqueued_at

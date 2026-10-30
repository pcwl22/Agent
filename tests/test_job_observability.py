"""Metrics distinguish cycles, failed attempts, stale snapshots and lease health."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import api_state, metrics
from app.config import settings
from app.models import JobStatus, ReviewJob, ReviewReport
from app.services import job_execution
from app.services.job_runtime import JobLeaseHeartbeat
from app.services.job_observability import record_claim, record_completion
from app.storage import InMemoryStore
from app.ports.views import attach_aggregate_views


class Recorder:
    def __init__(self):
        self.values = []
        self.observations = []
        self.labels_seen = []
        self.balance = 0

    def labels(self, **labels):
        self.labels_seen.append(labels)
        return self

    def set(self, value):
        self.values.append(value)

    def observe(self, value):
        self.observations.append(value)

    def inc(self):
        self.balance += 1

    def dec(self):
        self.balance -= 1


@pytest.fixture
def recorded(monkeypatch):
    recorders = {}
    for name in (
        "job_first_queue_duration_seconds",
        "job_cycle_duration_seconds",
        "worker_inflight_jobs",
        "worker_lease_heartbeat_timestamp_seconds",
        "worker_lease_heartbeat_failures_total",
        "job_queue_eligible",
        "job_queue_snapshot_timestamp_seconds",
        "job_queue_snapshot_errors_total",
        "worker_last_poll_timestamp_seconds",
    ):
        recorders[name] = Recorder()
        monkeypatch.setattr(metrics, name, recorders[name])
    monkeypatch.setattr(
        job_execution.rule_service, "sync_rule_state", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(settings, "job_run_inline", False)
    monkeypatch.setattr(settings, "job_retry_base_seconds", 0)
    monkeypatch.setattr(settings, "job_retry_max_seconds", 0)
    return recorders


def test_retry_records_first_queue_once_and_completion_only_after_success(recorded):
    store = InMemoryStore()
    created = datetime.now(timezone.utc) - timedelta(seconds=2)
    store.views.jobs.save_job(
        ReviewJob(
            job_id="observed",
            status=JobStatus.QUEUED,
            filename="synthetic.txt",
            created_at=created,
        )
    )

    class Agent:
        calls = 0

        def review(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise TimeoutError("injected")
            return ReviewReport(
                report_id="observed-report",
                contract_name="synthetic.txt",
                full_text="synthetic",
            )

    agent = Agent()
    job_execution.run_review_job(
        "observed", b"synthetic", "synthetic.txt", store=store, agent=agent
    )
    first = store.views.jobs.get_job("observed")
    assert first.status == JobStatus.QUEUED and first.completed_at is None
    assert len(recorded["job_first_queue_duration_seconds"].observations) == 1
    assert recorded["job_cycle_duration_seconds"].observations == []
    job_execution.run_review_job(
        "observed", b"synthetic", "synthetic.txt", store=store, agent=agent
    )
    terminal = store.views.jobs.get_job("observed")
    assert terminal.status == JobStatus.SUCCEEDED and terminal.cycle_attempts == 2
    assert terminal.first_started_at == first.first_started_at
    assert len(recorded["job_first_queue_duration_seconds"].observations) == 1
    assert len(recorded["job_cycle_duration_seconds"].observations) == 1
    assert (
        recorded["job_cycle_duration_seconds"].observations[0]
        == (terminal.completed_at - terminal.enqueued_at).total_seconds()
    )
    assert (
        recorded["job_first_queue_duration_seconds"].observations[0]
        == (terminal.first_started_at - terminal.enqueued_at).total_seconds()
    )
    assert recorded["job_cycle_duration_seconds"].labels_seen == [
        {"tenant_id": "default", "status": "succeeded"}
    ]
    assert recorded["worker_inflight_jobs"].balance == 0


def test_lost_owner_does_not_record_committed_completion(recorded):
    class LostOwnerStore(InMemoryStore):
        def update_job_if_owner(self, job, worker_id):
            return False

    store = LostOwnerStore()
    store.views.jobs.save_job(
        ReviewJob(job_id="lost", status=JobStatus.QUEUED, filename="synthetic.txt")
    )
    agent = SimpleNamespace(
        review=lambda *a, **kw: ReviewReport(
            report_id="lost-report",
            contract_name="synthetic.txt",
            full_text="synthetic",
        )
    )
    job_execution.run_review_job(
        "lost", b"synthetic", "synthetic.txt", store=store, agent=agent
    )
    assert recorded["job_cycle_duration_seconds"].observations == []
    assert store.views.jobs.get_job("lost").completed_at is None
    assert store.views.reports.get_report("lost-report") is None
    assert recorded["worker_inflight_jobs"].balance == 0


def test_manual_requeue_starts_a_new_first_queue_sample(recorded):
    store = InMemoryStore()
    store.views.jobs.save_job(
        ReviewJob(
            job_id="manual-cycle",
            status=JobStatus.QUEUED,
            filename="synthetic.txt",
            max_attempts=1,
        )
    )

    def fail(*args, **kwargs):
        raise TimeoutError("injected")

    agent = SimpleNamespace(review=fail)
    job_execution.run_review_job(
        "manual-cycle", b"synthetic", "synthetic.txt", store=store, agent=agent
    )
    assert store.views.jobs.get_job("manual-cycle").status == JobStatus.DEAD_LETTER
    store.views.jobs.requeue_job("manual-cycle", 2)
    job_execution.run_review_job(
        "manual-cycle", b"synthetic", "synthetic.txt", store=store, agent=agent
    )
    assert len(recorded["job_first_queue_duration_seconds"].observations) == 2
    assert len(recorded["job_cycle_duration_seconds"].observations) == 1
    assert store.views.jobs.get_job("manual-cycle").completed_at is None


def test_unknown_timezone_is_not_invented_for_metrics(recorded):
    job = ReviewJob(
        job_id="legacy",
        status=JobStatus.SUCCEEDED,
        filename="synthetic.txt",
        cycle_attempts=1,
        enqueued_at=datetime(2020, 1, 1),
        first_started_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc),
    )
    record_claim(job, "default")
    record_completion(job, "default")
    assert recorded["job_first_queue_duration_seconds"].observations == []
    assert recorded["job_cycle_duration_seconds"].observations == []


def test_legacy_adapter_failure_to_persist_does_not_emit_completion(recorded):
    class LegacyStore:
        def __init__(self):
            self.job = ReviewJob(
                job_id="legacy-write-failure",
                status=JobStatus.QUEUED,
                filename="synthetic.txt",
                enqueued_at=datetime.now(timezone.utc),
            )
            attach_aggregate_views(self)

        def get_job(self, job_id):
            return self.job.model_copy(deep=True)

        def save_job(self, job):
            if job.status == JobStatus.FAILED:
                raise OSError("injected persistence failure")
            self.job = job.model_copy(deep=True)

    def invalid(*args, **kwargs):
        raise ValueError("injected non-retryable input")

    store = LegacyStore()
    with pytest.raises(OSError, match="persistence failure"):
        job_execution.run_review_job(
            store.job.job_id,
            b"synthetic",
            "synthetic.txt",
            store=store,
            agent=SimpleNamespace(review=invalid),
        )
    api_state.JOBS.pop(store.job.job_id, None)
    assert recorded["job_cycle_duration_seconds"].observations == []
    assert recorded["worker_inflight_jobs"].balance == 0


def test_failed_census_does_not_publish_zero_or_freshness(recorded, monkeypatch):
    store = InMemoryStore()

    def fail():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(store.views.jobs, "get_job_queue_snapshot", fail)
    job_execution._refresh_job_queue_metrics(store)
    assert recorded["job_queue_eligible"].values == []
    assert recorded["job_queue_snapshot_timestamp_seconds"].values == []
    assert recorded["job_queue_snapshot_errors_total"].balance == 1


def test_poll_freshness_requires_successful_claim_query(recorded, monkeypatch):
    store = InMemoryStore()
    assert job_execution.run_queued_jobs_once(1, store=store, agent=object()) == 0
    assert len(recorded["worker_last_poll_timestamp_seconds"].values) == 1

    def fail(*args):
        raise RuntimeError("unavailable")

    monkeypatch.setattr(store.views.jobs, "claim_jobs", fail)
    with pytest.raises(RuntimeError):
        job_execution.run_queued_jobs_once(1, store=store, agent=object())
    assert len(recorded["worker_last_poll_timestamp_seconds"].values) == 1


@pytest.mark.parametrize("outcome", [True, False, "error"])
def test_lease_health_distinguishes_live_long_task_and_renewal_failure(
    outcome, recorded, monkeypatch
):
    def heartbeat(*args):
        if outcome == "error":
            raise RuntimeError("database unavailable")
        return outcome

    store = SimpleNamespace(
        tenant_id="tenant-health",
        views=SimpleNamespace(jobs=SimpleNamespace(heartbeat_job=heartbeat)),
    )
    guard = JobLeaseHeartbeat(
        store, "job-id-not-a-metric-label", "dynamic-worker-id", 60
    )
    monkeypatch.setattr(guard._stop, "wait", lambda timeout: guard._stop.set())
    guard._run()
    if outcome is True:
        assert not guard.ownership_lost.is_set()
        assert recorded["worker_lease_heartbeat_timestamp_seconds"].values
        assert recorded["worker_lease_heartbeat_failures_total"].balance == 0
    else:
        assert guard.ownership_lost.is_set()
        assert recorded["worker_lease_heartbeat_timestamp_seconds"].values == []
        assert recorded["worker_lease_heartbeat_failures_total"].labels_seen == [
            {
                "tenant_id": "tenant-health",
                "reason": "error" if outcome == "error" else "ownership_lost",
            }
        ]

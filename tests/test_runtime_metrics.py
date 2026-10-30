"""Runtime metrics wiring for workers, jobs, and PostgreSQL pools."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings, settings
from app.models import JobStatus, ReviewJob
from app.storage import InMemoryStore
from app.upload_utils import save_job_payload


class _MetricRecorder:
    def __init__(self) -> None:
        self.labels_seen: list[dict[str, object]] = []
        self.observations: list[float] = []
        self.increments = 0
        self.values: list[float] = []

    def labels(self, **labels):
        self.labels_seen.append(labels)
        return self

    def observe(self, value: float) -> None:
        self.observations.append(value)

    def inc(self) -> None:
        self.increments += 1

    def set(self, value: float) -> None:
        self.values.append(value)


def test_review_job_records_retry_and_processing_duration(monkeypatch, tmp_path: Path):
    from app.services import job_execution as jobs

    duration = _MetricRecorder()
    retries = _MetricRecorder()
    store = InMemoryStore()
    store.tenant_id = "tenant-metrics"
    monkeypatch.setattr(settings, "report_store_dir", str(tmp_path))
    monkeypatch.setattr(settings, "job_run_inline", False)
    monkeypatch.setattr(jobs, "job_processing_duration_seconds", duration)
    monkeypatch.setattr(jobs, "job_retries_total", retries)
    payload = save_job_payload(
        "job-metrics",
        "contract.txt",
        b"contract",
        tenant_id=store.tenant_id,
    )
    store.views.jobs.save_job(
        ReviewJob(
            job_id="job-metrics",
            status=JobStatus.QUEUED,
            filename="contract.txt",
            payload_path=str(payload),
            max_attempts=2,
        )
    )

    class FailingAgent:
        def review(self, *_args, **_kwargs):
            raise TimeoutError("provider timeout")

    jobs.run_review_job("job-metrics", None, "contract.txt", store=store, agent=FailingAgent())

    assert retries.labels_seen == [{"tenant_id": "tenant-metrics"}]
    assert retries.increments == 1
    assert duration.labels_seen == [
        {"tenant_id": "tenant-metrics", "status": JobStatus.QUEUED.value}
    ]
    assert len(duration.observations) == 1
    assert duration.observations[0] >= 0


def test_worker_batch_refreshes_queue_depth_metrics(monkeypatch):
    from app.services import job_execution as jobs

    queue_depth = _MetricRecorder()
    store = InMemoryStore()
    store.tenant_id = "tenant-queue"
    store.views.jobs.save_job(ReviewJob(job_id="queued", status=JobStatus.QUEUED, filename="q.txt"))
    store.views.jobs.save_job(ReviewJob(job_id="running", status=JobStatus.RUNNING, filename="r.txt"))
    store.views.jobs.save_job(ReviewJob(job_id="dead", status=JobStatus.DEAD_LETTER, filename="d.txt"))
    monkeypatch.setattr(jobs, "job_queue_size", queue_depth)

    assert jobs.run_queued_jobs_once(limit=0, store=store, agent=object()) == 0
    assert queue_depth.labels_seen == [
        {"tenant_id": "tenant-queue", "status": JobStatus.QUEUED.value},
        {"tenant_id": "tenant-queue", "status": JobStatus.RUNNING.value},
        {"tenant_id": "tenant-queue", "status": JobStatus.DEAD_LETTER.value},
    ]
    assert queue_depth.values == [1, 1, 1]


def test_worker_starts_metrics_server_only_when_configured(monkeypatch):
    from app import worker

    calls: list[tuple[int, str]] = []
    monkeypatch.setattr(settings, "worker_tenant_ids", "default")
    monkeypatch.setattr(settings, "worker_metrics_port", 9101)
    monkeypatch.setattr(settings, "worker_metrics_bind", "0.0.0.0")
    monkeypatch.setattr(worker, "start_http_server", lambda port, addr: calls.append((port, addr)))
    monkeypatch.setattr(worker, "get_store", lambda: object())
    monkeypatch.setattr(worker, "get_agent_for_tenant", lambda _tenant_id: object())
    monkeypatch.setattr(worker, "run_queued_jobs_once", lambda *_args, **_kwargs: 0)

    assert worker.main(["--once"]) == 0
    assert calls == [(9101, "0.0.0.0")]


@pytest.mark.parametrize("port", [-1, 65_536])
def test_worker_metrics_port_must_be_valid(port):
    with pytest.raises(RuntimeError, match="WORKER_METRICS_PORT"):
        Settings(worker_metrics_port=port).validate_security()


def test_postgres_pool_metrics_report_idle_and_active_connections(monkeypatch):
    from app import postgres_store
    from app.repositories.postgres import base as postgres_base

    recorder = _MetricRecorder()
    # _record_pool_metrics lives in the base mixin module; patch it where used.
    monkeypatch.setattr(postgres_base, "db_pool_connections_total", recorder)
    store = object.__new__(postgres_store.PostgresStore)

    class Pool:
        @staticmethod
        def get_stats():
            return {"pool_size": 7, "pool_available": 3}

    store._pool = Pool()
    store._record_pool_metrics()

    assert recorder.labels_seen == [{"state": "idle"}, {"state": "active"}]
    assert recorder.values == [3, 4]

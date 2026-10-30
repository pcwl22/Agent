"""Best-effort metrics; persisted job timing remains the source of truth."""

from datetime import datetime

from app import metrics
from app.models import JobStatus, ReviewJob
from app.ports.jobs import JobQueueSnapshot


def _duration(start: datetime | None, end: datetime | None) -> float | None:
    if (
        start is None
        or end is None
        or start.utcoffset() is None
        or end.utcoffset() is None
    ):
        return None
    return max(0.0, (end - start).total_seconds())


def record_claim(job: ReviewJob, tenant_id: str) -> None:
    elapsed = _duration(job.enqueued_at, job.first_started_at)
    if job.cycle_attempts == 1 and elapsed is not None:
        metrics.job_first_queue_duration_seconds.labels(tenant_id=tenant_id).observe(
            elapsed
        )
    if job.heartbeat_at is not None and job.heartbeat_at.utcoffset() is not None:
        metrics.worker_lease_heartbeat_timestamp_seconds.labels(
            tenant_id=tenant_id
        ).set(job.heartbeat_at.timestamp())


def record_completion(job: ReviewJob, tenant_id: str) -> None:
    elapsed = _duration(job.enqueued_at, job.completed_at)
    if (
        job.status in {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.DEAD_LETTER}
        and elapsed is not None
    ):
        metrics.job_cycle_duration_seconds.labels(
            tenant_id=tenant_id, status=job.status.value
        ).observe(elapsed)


def publish_snapshot(snapshot: JobQueueSnapshot, tenant_id: str) -> None:
    for metric, value in (
        (metrics.job_queue_eligible, snapshot["ready"]),
        (metrics.job_queue_deferred, snapshot["deferred"]),
        (metrics.job_queue_active_running, snapshot["active_running"]),
        (metrics.job_queue_expired_running, snapshot["expired_running"]),
        (
            metrics.job_queue_oldest_eligible_age_seconds,
            snapshot["oldest_ready_age_seconds"],
        ),
        (metrics.job_queue_snapshot_timestamp_seconds, snapshot["observed_at"]),
    ):
        metric.labels(tenant_id=tenant_id).set(value)

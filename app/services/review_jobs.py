"""Application services for review-job creation and lookup."""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Callable
from typing import NoReturn

from app import api_state, metrics
from app.services.store_access import audit, audit_record, save_job
from app.auth import ActorContext
from app.config import settings
from app.models import JobStatus, ReviewJob, ReviewPerspective
from app.ports.views import StoreWithViews
from app.ports.errors import JobQueueFull
from app.services.exceptions import (
    ConflictError,
    NotFoundError,
    ServiceError,
    ValidationError,
    JobCapacityError,
    JobAdmissionUnavailableError,
)
from app.upload_utils import UploadedContract, delete_job_payload, save_job_payload


def cache_job(job: ReviewJob) -> None:
    if job.status in {JobStatus.QUEUED, JobStatus.RUNNING}:
        api_state.JOBS[job.job_id] = job
    else:
        api_state.JOBS.pop(job.job_id, None)


def _save_job_or_cleanup(job: ReviewJob, store: StoreWithViews) -> None:
    try:
        save_job(job, store=store)
    except Exception:
        delete_job_payload(job.payload_path)
        raise


def persist_review_job(
    upload: UploadedContract,
    span_extraction: bool,
    review_perspective: ReviewPerspective,
    idempotency_key: str | None,
    store: StoreWithViews,
    actor: ActorContext | None = None,
    *,
    contract_id: str | None = None,
) -> tuple[ReviewJob, bool]:
    """Persist a new review job and return ``(job, created)``."""
    key_hash = fingerprint = None
    if idempotency_key is not None:
        normalized_key = idempotency_key.strip()
        if not normalized_key or len(normalized_key) > 128:
            raise ValidationError("Idempotency-Key 长度必须为 1-128")
        key_hash = hashlib.sha256(normalized_key.encode("utf-8")).hexdigest()
        fingerprint = hashlib.sha256(b"\x00".join((
            upload.data, upload.filename.encode("utf-8"), str(span_extraction).encode("ascii"),
            review_perspective.value.encode("utf-8"),
        ))).hexdigest()
    admission = getattr(store.views.jobs, "admit_job_with_audit", None)
    require_admission = settings.job_tenant_max_inflight > 0 or contract_id is not None
    if require_admission and not callable(admission):
        raise JobAdmissionUnavailableError("当前存储不支持事务队列准入")
    job = ReviewJob(
        job_id=f"job-{uuid.uuid4().hex[:10]}",
        status=JobStatus.QUEUED,
        filename=upload.filename,
        use_span_extraction=span_extraction,
        review_perspective=review_perspective,
        max_attempts=settings.job_max_attempts,
        next_run_at=datetime.now(timezone.utc),
    )
    payload_path = save_job_payload(
        job.job_id,
        upload.filename,
        upload.data,
        tenant_id=getattr(store, "tenant_id", "default"),
    )
    job.payload_path = str(payload_path)
    job.enqueued_at = job.created_at
    job.cycle_attempts = 0
    audit_entry = audit_record(
        "job.create",
        "job",
        job.job_id,
        {"filename": upload.filename, "review_perspective": review_perspective.value,
         "admission_limit": settings.job_tenant_max_inflight, "contract_id": contract_id},
        actor=actor,
    )
    if require_admission:
        assert callable(admission)
        try:
            persisted_job, created = admission(
                job, audit_entry, settings.job_tenant_max_inflight,
                key_hash=key_hash, fingerprint=fingerprint, contract_id=contract_id,
            )
        except JobQueueFull as exc:
            delete_job_payload(job.payload_path)
            _raise_capacity(store, "create", exc)
        except ValueError as exc:
            delete_job_payload(job.payload_path)
            raise ConflictError("幂等键已用于不同审查请求") from exc
        except Exception:
            delete_job_payload(job.payload_path)
            raise
        if not created:
            delete_job_payload(job.payload_path)
        cache_job(persisted_job)
        return persisted_job, created
    used_atomic_audit = False
    if key_hash is not None and fingerprint is not None:
        atomic_create = getattr(store.views.jobs, "create_job_idempotently_with_audit", None)
        if callable(atomic_create):
            used_atomic_audit = True
            try:
                persisted_job, created = atomic_create(
                    job, key_hash, fingerprint, audit_entry
                )
            except ValueError as exc:
                delete_job_payload(job.payload_path)
                raise ConflictError("幂等键已用于不同审查请求") from exc
            except Exception:
                delete_job_payload(job.payload_path)
                raise
            if not created:
                delete_job_payload(job.payload_path)
                cache_job(persisted_job)
                return persisted_job, False
            job = persisted_job
        elif hasattr(store.views.jobs, "create_job_idempotently"):
            try:
                persisted_job, created = store.views.jobs.create_job_idempotently(
                    job, key_hash, fingerprint
                )
            except ValueError as exc:
                delete_job_payload(job.payload_path)
                raise ConflictError("幂等键已用于不同审查请求") from exc
            except Exception:
                delete_job_payload(job.payload_path)
                raise
            if not created:
                delete_job_payload(job.payload_path)
                cache_job(persisted_job)
                return persisted_job, False
            job = persisted_job
        else:
            _save_job_or_cleanup(job, store)
    else:
        atomic_create = getattr(store.views.jobs, "create_job_with_audit", None)
        if callable(atomic_create):
            used_atomic_audit = True
            try:
                atomic_create(job, audit_entry)
            except Exception:
                delete_job_payload(job.payload_path)
                raise
        else:
            _save_job_or_cleanup(job, store)
    cache_job(job)
    if not used_atomic_audit:
        audit(
            "job.create",
            "job",
            job.job_id,
            {"filename": upload.filename, "review_perspective": review_perspective.value},
            store=store,
            actor=actor,
        )
    return job, True


def _raise_capacity(store: StoreWithViews, operation: str, exc: JobQueueFull) -> NoReturn:
    metrics.job_admission_rejections_total.labels(
        tenant_id=getattr(store, "tenant_id", "default"), operation=operation,
    ).inc()
    raise JobCapacityError(
        "当前租户后台任务已满，请稍后重试；所选文件和已上传合同将保留",
        retry_after_seconds=settings.job_admission_retry_after_seconds,
    ) from exc


def get_review_job(job_id: str, store: StoreWithViews) -> ReviewJob:
    if hasattr(store.views.jobs, "get_job"):
        job = store.views.jobs.get_job(job_id)
        if job is not None:
            cache_job(job)
        else:
            api_state.JOBS.pop(job_id, None)
    else:
        job = api_state.JOBS.get(job_id)
    if job is None:
        raise NotFoundError("任务不存在")
    return job


def delete_dead_letter_job(
    job_id: str,
    store: StoreWithViews,
    actor: ActorContext,
    *,
    cleanup_payload: Callable[[str | None], None] = delete_job_payload,
) -> dict[str, str]:
    """Delete a dead-letter job and its persisted payload."""
    job = store.views.jobs.get_job(job_id) if hasattr(store.views.jobs, "get_job") else api_state.JOBS.get(job_id)
    if job is None:
        raise NotFoundError("任务不存在")
    if job.status != JobStatus.DEAD_LETTER:
        raise ConflictError("只有死信任务可以删除")
    audit_entry = audit_record(
        "job.deleted", "job", job_id, {"status": "dead_letter"}, actor=actor
    )
    atomic_delete = getattr(store.views.jobs, "delete_dead_letter_job_with_audit", None)
    delete_job = atomic_delete if callable(atomic_delete) else getattr(
        store.views.jobs, "delete_dead_letter_job", None
    )
    if not callable(delete_job):
        raise ServiceError("当前存储不支持删除死信任务")
    deleted = (
        delete_job(job_id, audit_entry)
        if callable(atomic_delete)
        else delete_job(job_id)
    )
    if not deleted:
        raise ConflictError("任务状态已被其他操作更新")
    api_state.JOBS.pop(job_id, None)
    cleanup_payload(job.payload_path)
    if not callable(atomic_delete):
        audit(
            "job.deleted", "job", job_id, {"status": "dead_letter"},
            store=store, actor=actor,
        )
    return {"status": "deleted", "job_id": job_id}


def retry_dead_letter_job(job_id: str, store: StoreWithViews, actor: ActorContext) -> ReviewJob:
    """Requeue a dead-letter job with a fresh attempt allowance."""
    job = store.views.jobs.get_job(job_id) if hasattr(store.views.jobs, "get_job") else api_state.JOBS.get(job_id)
    if job is None:
        raise NotFoundError("任务不存在")
    if job.status != JobStatus.DEAD_LETTER:
        raise ConflictError("只有死信任务可以人工重试")
    if not job.payload_path or not Path(job.payload_path).is_file():
        raise ConflictError("任务原始载荷已不存在，无法重试")
    audit_entry = audit_record(
        "job.requeued",
        "job",
        job_id,
        {
            "attempts": job.attempts, "additional_attempts": settings.job_max_attempts,
            "previous_cycle": job.model_dump(mode="json", include={
                "enqueued_at", "first_started_at", "completed_at", "cycle_attempts",
            }),
        },
        actor=actor,
    )
    atomic_requeue = getattr(store.views.jobs, "requeue_job_with_audit", None)
    guarded_requeue = getattr(store.views.jobs, "requeue_job_with_admission", None)
    used_guarded_requeue = settings.job_tenant_max_inflight > 0
    if used_guarded_requeue:
        if not callable(guarded_requeue):
            raise JobAdmissionUnavailableError("当前存储不支持事务队列准入")
        audit_entry["detail"]["admission_limit"] = settings.job_tenant_max_inflight
        try:
            requeued = guarded_requeue(job_id, settings.job_max_attempts, audit_entry, settings.job_tenant_max_inflight)
        except JobQueueFull as exc:
            _raise_capacity(store, "requeue", exc)
    elif callable(atomic_requeue):
        requeued = atomic_requeue(job_id, settings.job_max_attempts, audit_entry)
    elif hasattr(store.views.jobs, "requeue_job"):
        requeued = store.views.jobs.requeue_job(job_id, settings.job_max_attempts)
    else:
        job.status = JobStatus.QUEUED
        job.max_attempts = job.attempts + settings.job_max_attempts
        job.next_run_at = datetime.now(timezone.utc)
        job.enqueued_at = job.next_run_at
        job.first_started_at = None
        job.completed_at = None
        job.cycle_attempts = 0
        job.error = None
        job.dead_lettered_at = None
        save_job(job, store=store)
        requeued = job
    if requeued is None:
        raise ConflictError("任务状态已被其他操作更新")
    cache_job(requeued)
    if not used_guarded_requeue and not callable(atomic_requeue):
        audit(
            "job.requeued", "job", job_id,
            {**audit_entry["detail"], "max_attempts": requeued.max_attempts},
            store=store, actor=actor,
        )
    return requeued

"""Async review job routes."""
from __future__ import annotations

import threading
import time
import uuid
import hashlib
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from app import api_state
from app.api_helpers import (
    audit,
    audit_record,
    delete_report as delete_stored_report,
    list_jobs,
    load_job,
    save_job,
    save_report,
)
from app.auth import ActorContext, require_api_key, require_scopes
from app.config import settings
from app.dependencies import get_agent, get_store, get_tenant_agent, get_tenant_store
from app.logger import get_logger
from app.metrics import job_processing_duration_seconds, job_queue_size, job_retries_total
from app.models import JobStatus, ReviewJob, ReviewPerspective
from app.postgres_store import AuditWriteError
from app.upload_utils import delete_job_payload, read_contract_upload, read_job_payload, save_job_payload
from app.services import canary as canary_service
from app.services import rules as rule_service
from app.services.job_runtime import JobLeaseHeartbeat, calculate_retry_delay

logger = get_logger("api")
router = APIRouter(
    dependencies=[
        Depends(require_api_key),
        Depends(require_scopes("contract:review")),
    ]
)
_WORKER_ID = f"api-{uuid.uuid4().hex[:12]}"
_PUBLIC_JOB_FAILURE = "审查任务执行失败"
_PUBLIC_JOB_DEAD_LETTER = "审查任务多次重试后仍失败"


@router.post("/review-jobs", response_model=ReviewJob)
async def create_review_job(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    span_extraction: bool = Form(default=False),
    review_perspective: ReviewPerspective = Form(default=ReviewPerspective.NEUTRAL),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    actor_context: ActorContext = Depends(require_api_key),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> ReviewJob:
    """创建异步审查任务。"""
    upload = await read_contract_upload(file)
    # 任务落盘 + DB 写 + 审计都是同步 IO;移入线程池,池耗尽时(timeout 10s)
    # 不再卡住事件循环上的所有请求。
    job, created = await run_in_threadpool(
        _persist_review_job,
        upload,
        span_extraction,
        review_perspective,
        idempotency_key,
        store,
        actor_context,
    )
    if created and settings.job_run_inline:
        background_tasks.add_task(
            run_review_job,
            job.job_id,
            None,
            upload.filename,
            span_extraction,
            review_perspective,
            store,
            agent,
        )
    return job


def _persist_review_job(
    upload: Any,
    span_extraction: bool,
    review_perspective: ReviewPerspective,
    idempotency_key: str | None,
    store: Any,
    actor_context: ActorContext | None = None,
) -> tuple[ReviewJob, bool]:
    """Persist a new review job; returns (job, created)."""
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
    audit_entry = audit_record(
        "job.create",
        "job",
        job.job_id,
        {"filename": upload.filename, "review_perspective": review_perspective.value},
        actor=actor_context,
    )
    used_atomic_audit = False
    if idempotency_key is not None:
        normalized_key = idempotency_key.strip()
        if not normalized_key or len(normalized_key) > 128:
            delete_job_payload(job.payload_path)
            raise HTTPException(status_code=400, detail="Idempotency-Key 长度必须为 1-128")
        key_hash = hashlib.sha256(normalized_key.encode("utf-8")).hexdigest()
        fingerprint = hashlib.sha256(
            b"\x00".join(
                (
                    upload.data,
                    upload.filename.encode("utf-8"),
                    str(span_extraction).encode("ascii"),
                    review_perspective.value.encode("utf-8"),
                )
            )
        ).hexdigest()
        atomic_create = getattr(store, "create_job_idempotently_with_audit", None)
        if callable(atomic_create):
            used_atomic_audit = True
            try:
                persisted_job, created = atomic_create(
                    job,
                    key_hash,
                    fingerprint,
                    audit_entry,
                )
            except ValueError as exc:
                delete_job_payload(job.payload_path)
                raise HTTPException(status_code=409, detail="幂等键已用于不同审查请求") from exc
            except AuditWriteError as exc:
                delete_job_payload(job.payload_path)
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            except Exception:
                delete_job_payload(job.payload_path)
                raise
            if not created:
                delete_job_payload(job.payload_path)
                _cache_job(persisted_job)
                return persisted_job, False
            job = persisted_job
        elif hasattr(store, "create_job_idempotently"):
            try:
                persisted_job, created = store.create_job_idempotently(
                    job,
                    key_hash,
                    fingerprint,
                )
            except ValueError as exc:
                delete_job_payload(job.payload_path)
                raise HTTPException(status_code=409, detail="幂等键已用于不同审查请求") from exc
            except Exception:
                delete_job_payload(job.payload_path)
                raise
            if not created:
                delete_job_payload(job.payload_path)
                _cache_job(persisted_job)
                return persisted_job, False
            job = persisted_job
        else:
            _save_job_or_cleanup(job, store)
    else:
        atomic_create = getattr(store, "create_job_with_audit", None)
        if callable(atomic_create):
            used_atomic_audit = True
            try:
                atomic_create(job, audit_entry)
            except AuditWriteError as exc:
                delete_job_payload(job.payload_path)
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            except Exception:
                delete_job_payload(job.payload_path)
                raise
        else:
            _save_job_or_cleanup(job, store)
    _cache_job(job)
    if not used_atomic_audit:
        audit(
            "job.create",
            "job",
            job.job_id,
            {"filename": upload.filename, "review_perspective": review_perspective.value},
            store=store,
            actor=actor_context,
        )
    return job, True


def _save_job_or_cleanup(job: ReviewJob, store: Any) -> None:
    try:
        save_job(job, store=store)
    except Exception:
        delete_job_payload(job.payload_path)
        raise


def _cache_job(job: ReviewJob) -> None:
    if job.status in {JobStatus.QUEUED, JobStatus.RUNNING}:
        api_state.JOBS[job.job_id] = job
    else:
        api_state.JOBS.pop(job.job_id, None)


@router.get("/review-jobs/{job_id}", response_model=ReviewJob)
def get_review_job(job_id: str, store: Any = Depends(get_tenant_store)) -> ReviewJob:
    """查询异步审查任务状态。"""
    if hasattr(store, "get_job"):
        job = store.get_job(job_id)
        if job is not None:
            _cache_job(job)
        else:
            api_state.JOBS.pop(job_id, None)
    else:
        job = api_state.JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


@router.delete("/review-jobs/{job_id}")
def delete_dead_letter_review_job(
    job_id: str,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> dict[str, str]:
    job = store.get_job(job_id) if hasattr(store, "get_job") else api_state.JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job.status != JobStatus.DEAD_LETTER:
        raise HTTPException(status_code=409, detail="只有死信任务可以删除")
    audit_entry = audit_record(
        "job.deleted",
        "job",
        job_id,
        {"status": "dead_letter"},
        actor=actor_context,
    )
    atomic_delete = getattr(store, "delete_dead_letter_job_with_audit", None)
    delete_job = atomic_delete if callable(atomic_delete) else getattr(
        store, "delete_dead_letter_job", None
    )
    if not callable(delete_job):
        raise HTTPException(status_code=503, detail="当前存储不支持删除死信任务")
    try:
        deleted = delete_job(job_id, audit_entry) if callable(atomic_delete) else delete_job(job_id)
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=409, detail="任务状态已被其他操作更新")
    api_state.JOBS.pop(job_id, None)
    _delete_job_payload_safely(
        job.payload_path,
        store=store,
        cleanup_id=job.job_id,
    )
    if not callable(atomic_delete):
        audit(
            "job.deleted",
            "job",
            job_id,
            {"status": "dead_letter"},
            store=store,
            actor=actor_context,
        )
    return {"status": "deleted", "job_id": job_id}


@router.post("/review-jobs/{job_id}/retry", response_model=ReviewJob)
def retry_review_job(
    job_id: str,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> ReviewJob:
    job = store.get_job(job_id) if hasattr(store, "get_job") else api_state.JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job.status != JobStatus.DEAD_LETTER:
        raise HTTPException(status_code=409, detail="只有死信任务可以人工重试")
    if not job.payload_path or not Path(job.payload_path).is_file():
        raise HTTPException(status_code=409, detail="任务原始载荷已不存在，无法重试")
    audit_entry = audit_record(
        "job.requeued",
        "job",
        job_id,
        {"attempts": job.attempts, "additional_attempts": settings.job_max_attempts},
        actor=actor_context,
    )
    atomic_requeue = getattr(store, "requeue_job_with_audit", None)
    if callable(atomic_requeue):
        try:
            requeued = atomic_requeue(job_id, settings.job_max_attempts, audit_entry)
        except AuditWriteError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    elif hasattr(store, "requeue_job"):
        requeued = store.requeue_job(job_id, settings.job_max_attempts)
    else:
        job.status = JobStatus.QUEUED
        job.max_attempts = job.attempts + settings.job_max_attempts
        job.next_run_at = datetime.now(timezone.utc)
        job.error = None
        job.dead_lettered_at = None
        save_job(job, store=store)
        requeued = job
    if requeued is None:
        raise HTTPException(status_code=409, detail="任务状态已被其他操作更新")
    _cache_job(requeued)
    if not callable(atomic_requeue):
        audit(
            "job.requeued",
            "job",
            job_id,
            {"attempts": requeued.attempts, "max_attempts": requeued.max_attempts},
            store=store,
            actor=actor_context,
        )
    return requeued


def run_review_job(
    job_id: str,
    data: bytes | None,
    filename: str,
    span_extraction: bool = False,
    review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
    store: Any | None = None,
    agent: Any | None = None,
    claimed_job: ReviewJob | None = None,
) -> None:
    store = store or get_store()
    agent = agent or get_agent()
    job = claimed_job
    claimed_with_lease = job is not None
    if job is None and hasattr(store, "claim_job"):
        job = store.claim_job(job_id, _WORKER_ID, settings.job_lease_seconds)
        claimed_with_lease = job is not None
    if job is None and not hasattr(store, "claim_job"):
        job = api_state.JOBS.get(job_id) or load_job(job_id, store=store)
        if job is not None and job.status != JobStatus.QUEUED:
            job = None
        if job is not None:
            job.status = JobStatus.RUNNING
            job.attempts += 1
            job.lease_owner = _WORKER_ID
    if job is None:
        logger.info("异步审查任务不存在或已被其他 worker 领取: %s", job_id)
        return
    started_at = time.perf_counter()
    tenant_id = getattr(store, "tenant_id", "default")
    worker_id = job.lease_owner or _WORKER_ID
    _cache_job(job)
    job.status = JobStatus.RUNNING
    job.updated_at = datetime.now(timezone.utc)
    if not claimed_with_lease:
        save_job(job, store=store)
    lease_guarded = hasattr(store, "heartbeat_job") and hasattr(store, "update_job_if_owner")
    heartbeat: JobLeaseHeartbeat | None = None
    if lease_guarded:
        heartbeat = JobLeaseHeartbeat(
            store,
            job_id,
            worker_id,
            settings.job_lease_seconds,
        )
        heartbeat.start()
    try:
        review_data = data if data is not None else read_job_payload(job.payload_path or "")
        perspective = job.review_perspective if job.review_perspective else ReviewPerspective(review_perspective)
        rule_service.sync_rule_state(agent, store)
        report = agent.review(
            review_data,
            job.filename or filename,
            use_span_extraction=job.use_span_extraction if job else span_extraction,
            review_perspective=perspective,
        )
        if lease_guarded and (
            (heartbeat is not None and heartbeat.ownership_lost.is_set())
            or not store.heartbeat_job(job_id, worker_id, settings.job_lease_seconds)
        ):
            logger.warning("任务所有权已转移，丢弃旧 worker 结果: %s", job_id)
            api_state.JOBS.pop(job_id, None)
            return
        job.status = JobStatus.SUCCEEDED
        job.report_id = report.report_id
        job.error = None
        job.lease_owner = None
        job.lease_expires_at = None
        job.heartbeat_at = datetime.now(timezone.utc)
        job.updated_at = datetime.now(timezone.utc)
        completion_audits = [
            audit_record(
                "job.succeeded",
                "job",
                job.job_id,
                {"report_id": report.report_id, "review_perspective": perspective.value},
            ),
            audit_record(
                "report.create",
                "report",
                report.report_id,
                {
                    "filename": filename,
                    "job_id": job_id,
                    "review_perspective": perspective.value,
                },
            ),
        ]
        atomic_completion = getattr(store, "complete_job_with_report_and_audit", None)
        transactional_completion = lease_guarded and (
            callable(atomic_completion) or hasattr(store, "complete_job_with_report")
        )
        if transactional_completion:
            try:
                if callable(atomic_completion):
                    completed = atomic_completion(
                        job, report, worker_id, completion_audits
                    )
                else:
                    completed = store.complete_job_with_report(job, report, worker_id)
            except AuditWriteError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("任务与报告事务写入失败: %s", job_id)
                api_state.JOBS.pop(job_id, None)
                return
            if not completed:
                logger.warning("任务所有权已转移，拒绝旧 worker 完成写入: %s", job_id)
                api_state.JOBS.pop(job_id, None)
                return
        else:
            save_report(report, store=store)
        if lease_guarded and not transactional_completion:
            try:
                completed = store.update_job_if_owner(job, worker_id)
            except Exception:  # noqa: BLE001
                logger.exception("任务完成状态写入失败: %s", job_id)
                _delete_report_safely(report.report_id, store)
                api_state.JOBS.pop(job_id, None)
                return
            if not completed:
                logger.warning("任务所有权已转移，拒绝旧 worker 完成写入: %s", job_id)
                _delete_report_safely(report.report_id, store)
                api_state.JOBS.pop(job_id, None)
                return
        if not lease_guarded:
            save_job(job, store=store)
        _cache_job(job)
        _delete_job_payload_safely(
            job.payload_path,
            store=store,
            job_id=job.job_id,
        )
        if not callable(atomic_completion):
            audit(
                "job.succeeded",
                "job",
                job.job_id,
                {"report_id": report.report_id, "review_perspective": perspective.value},
                store=store,
            )
            audit(
                "report.create",
                "report",
                report.report_id,
                {"filename": filename, "job_id": job_id, "review_perspective": perspective.value},
                store=store,
            )
        canary_service.observe_report(report=report, agent=agent, store=store)
    except Exception as exc:  # noqa: BLE001
        logger.exception("异步审查任务失败: %s", job_id)
        now = datetime.now(timezone.utc)
        retryable = _is_retryable_job_error(exc)
        job.last_error_code = _job_error_code(exc)
        job.last_error_at = now
        if retryable and job.attempts < job.max_attempts:
            job.status = JobStatus.QUEUED
            job.error = None
            job.next_run_at = now + timedelta(
                seconds=calculate_retry_delay(
                    job.attempts,
                    base_seconds=settings.job_retry_base_seconds,
                    max_seconds=settings.job_retry_max_seconds,
                    jitter_ratio=settings.job_retry_jitter_ratio,
                )
            )
        elif retryable:
            job.status = JobStatus.DEAD_LETTER
            job.error = _PUBLIC_JOB_DEAD_LETTER
            job.next_run_at = None
            job.dead_lettered_at = now
        else:
            job.status = JobStatus.FAILED
            job.error = _PUBLIC_JOB_FAILURE
            job.next_run_at = None
        job.lease_owner = None
        job.lease_expires_at = None
        job.heartbeat_at = now
        job.updated_at = now
        action = {
            JobStatus.QUEUED: "job.retry_scheduled",
            JobStatus.DEAD_LETTER: "job.dead_letter",
            JobStatus.FAILED: "job.failed",
        }[job.status]
        audit_detail = {
            "error": job.error,
            "error_code": job.last_error_code,
            "attempts": job.attempts,
            "max_attempts": job.max_attempts,
            "next_run_at": job.next_run_at.isoformat() if job.next_run_at else None,
        }
        audit_committed = False
        try:
            atomic_update = getattr(store, "update_job_if_owner_with_audit", None)
            if lease_guarded and callable(atomic_update):
                updated = atomic_update(
                    job,
                    worker_id,
                    audit_record(action, "job", job.job_id, audit_detail),
                )
                audit_committed = bool(updated)
            else:
                updated = store.update_job_if_owner(job, worker_id) if lease_guarded else True
        except Exception:  # noqa: BLE001
            logger.exception("任务失败状态写入失败: %s", job_id)
            updated = False
        if updated:
            if job.status == JobStatus.QUEUED:
                job_retries_total.labels(tenant_id=tenant_id).inc()
            if not lease_guarded:
                save_job(job, store=store)
            _cache_job(job)
            if job.status == JobStatus.FAILED:
                _delete_job_payload_safely(
                    job.payload_path,
                    store=store,
                    job_id=job.job_id,
                )
            if job.status == JobStatus.QUEUED and settings.job_run_inline:
                _schedule_inline_retry(job, store, agent)
            if not audit_committed:
                audit(action, "job", job.job_id, audit_detail, store=store)
        else:
            logger.warning("任务所有权已转移，拒绝旧 worker 失败写入: %s", job_id)
            api_state.JOBS.pop(job_id, None)
    finally:
        if heartbeat is not None:
            heartbeat.stop()
        job_processing_duration_seconds.labels(
            tenant_id=tenant_id,
            status=job.status.value,
        ).observe(time.perf_counter() - started_at)


def _delete_job_payload_safely(
    path: str | None,
    *,
    store: Any | None = None,
    job_id: str | None = None,
    cleanup_id: str | None = None,
) -> bool:
    try:
        delete_job_payload(path)
    except Exception:  # noqa: BLE001
        logger.exception("任务载荷清理失败: %s", path)
        if store is not None and cleanup_id:
            fail = getattr(store, "fail_job_payload_cleanup", None)
            if callable(fail):
                try:
                    fail(cleanup_id, "filesystem unlink failed")
                except Exception:  # noqa: BLE001
                    logger.exception("任务载荷清理失败状态写入失败: %s", cleanup_id)
        return False
    if store is not None and path and job_id:
        mark_cleaned = getattr(store, "mark_terminal_job_payload_cleaned", None)
        if callable(mark_cleaned):
            try:
                mark_cleaned(job_id, path)
            except Exception:  # noqa: BLE001
                logger.exception("任务载荷清理标记失败: job=%s path=%s", job_id, path)
    if store is not None and cleanup_id:
        complete = getattr(store, "complete_job_payload_cleanup", None)
        if callable(complete):
            try:
                complete(cleanup_id)
            except Exception:  # noqa: BLE001
                logger.exception("任务载荷清理队列确认失败: %s", cleanup_id)
    return True


def _schedule_inline_retry(job: ReviewJob, store: Any, agent: Any) -> None:
    """内联模式下自调度重试。

    API 进程没有任务轮询器:失败任务被置回 QUEUED 并设 next_run_at 后,
    若不在进程内排定时器,重试永远不会执行(用户端永久显示排队中)。
    +1s 缓冲对齐 claim 的 DB 端 next_run_at <= now() 判定。
    进程重启会丢失定时器 —— 需要跨重启恢复的部署应使用 JOB_RUN_INLINE=false
    并运行独立 worker(python -m app.worker)。
    """
    delay = 0.0
    if job.next_run_at is not None:
        delay = max(0.0, (job.next_run_at - datetime.now(timezone.utc)).total_seconds())
    timer = threading.Timer(
        delay + 1.0,
        run_queued_jobs_once,
        kwargs={"store": store, "agent": agent},
    )
    timer.daemon = True
    timer.start()
    logger.info(
        "内联任务重试已排定: job=%s delay=%.1fs attempts=%d/%d",
        job.job_id,
        delay + 1.0,
        job.attempts,
        job.max_attempts,
    )


def _delete_report_safely(report_id: str, store: Any) -> None:
    try:
        delete_stored_report(report_id, store=store)
    except Exception:  # noqa: BLE001
        logger.exception("旧 worker 孤儿报告清理失败: %s", report_id)


def _is_retryable_job_error(exc: Exception) -> bool:
    return not isinstance(exc, (ValueError, FileNotFoundError, IsADirectoryError))


def _job_error_code(exc: Exception) -> str:
    if isinstance(exc, FileNotFoundError):
        return "payload_missing"
    if isinstance(exc, ValueError):
        return "invalid_input"
    if isinstance(exc, TimeoutError):
        return "timeout"
    return "temporary_internal_error"


def run_queued_jobs_once(
    limit: int = 10,
    *,
    store: Any | None = None,
    agent: Any | None = None,
    worker_id: str = _WORKER_ID,
) -> int:
    """Run persisted queued/running jobs once.

    This is intentionally framework-agnostic so it can later be called by a CLI,
    scheduler, or a dedicated worker process.
    """
    store = store or get_store()
    agent = agent or get_agent()
    limit = max(0, limit)
    _reconcile_terminal_job_payloads(store)
    _purge_expired_dead_letters(store)
    if hasattr(store, "sweep_exhausted_jobs"):
        store.sweep_exhausted_jobs()
    if hasattr(store, "claim_jobs"):
        processed = 0
        while processed < limit:
            candidates = store.claim_jobs(1, worker_id, settings.job_lease_seconds)
            if not candidates:
                break
            job = candidates[0]
            run_review_job(
                job.job_id,
                None,
                job.filename,
                job.use_span_extraction,
                job.review_perspective,
                store,
                agent,
                job,
            )
            processed += 1
        _refresh_job_queue_metrics(store)
        return processed
    else:
        candidates = list_jobs(status=JobStatus.QUEUED.value, store=store)[:limit]
    for job in candidates:
        run_review_job(
            job.job_id,
            None,
            job.filename,
            job.use_span_extraction,
            job.review_perspective,
            store,
            agent,
            job if hasattr(store, "claim_jobs") else None,
        )
    _refresh_job_queue_metrics(store)
    return len(candidates)


def _refresh_job_queue_metrics(store: Any) -> None:
    counter = getattr(store, "count_jobs_by_status", None)
    if callable(counter):
        counts = counter()
    else:
        counts: dict[str, int] = {}
        for job in list_jobs(store=store):
            counts[job.status.value] = counts.get(job.status.value, 0) + 1
    tenant_id = getattr(store, "tenant_id", "default")
    for status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.DEAD_LETTER):
        job_queue_size.labels(tenant_id=tenant_id, status=status.value).set(
            counts.get(status.value, 0)
        )


def _reconcile_terminal_job_payloads(store: Any, *, limit: int = 100) -> int:
    """Retry cleanup for terminal job payloads left by a prior filesystem error."""
    cleaned = 0
    list_cleanups = getattr(store, "list_job_payload_cleanups", None)
    if callable(list_cleanups):
        try:
            queued_rows = list_cleanups(limit)
        except Exception:  # noqa: BLE001
            logger.exception("任务载荷清理队列扫描失败")
            queued_rows = []
        for cleanup_id, payload_path in queued_rows:
            if _delete_job_payload_safely(
                payload_path,
                store=store,
                cleanup_id=cleanup_id,
            ):
                cleaned += 1

    remaining = max(0, int(limit) - len(queued_rows) if callable(list_cleanups) else int(limit))
    if remaining == 0:
        return cleaned
    list_payloads = getattr(store, "list_terminal_job_payloads", None)
    if not callable(list_payloads):
        return cleaned
    try:
        rows = list_payloads(remaining)
    except Exception:  # noqa: BLE001
        logger.exception("任务载荷残留扫描失败")
        return cleaned
    for job_id, payload_path in rows:
        if _delete_job_payload_safely(
            payload_path,
            store=store,
            job_id=job_id,
        ):
            cleaned += 1
    if cleaned:
        logger.info("任务载荷残留清理完成: cleaned=%d", cleaned)
    return cleaned


def _purge_expired_dead_letters(store: Any) -> None:
    before = datetime.now(timezone.utc) - timedelta(
        days=settings.job_dead_letter_retention_days
    )
    atomic_purge = getattr(store, "purge_expired_dead_letter_jobs_with_audit", None)
    if callable(atomic_purge):
        template = audit_record(
            "job.retention_purged",
            "job",
            "",
            {"retention_days": settings.job_dead_letter_retention_days},
        )
        rows = atomic_purge(before, template)
    else:
        purge = getattr(store, "purge_expired_dead_letter_jobs", None)
        if not callable(purge):
            return
        rows = purge(before)
    for job_id, payload_path in rows:
        api_state.JOBS.pop(job_id, None)
        _delete_job_payload_safely(
            payload_path,
            store=store,
            cleanup_id=job_id,
        )
        if callable(atomic_purge):
            continue
        audit(
            "job.retention_purged",
            "job",
            job_id,
            {"retention_days": settings.job_dead_letter_retention_days},
            store=store,
        )

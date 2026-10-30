"""Review-job execution orchestration shared by API and worker processes."""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast

from app import api_state, metrics
from app.agent import ContractReviewAgent
from app.services.store_access import (
    audit,
    audit_record,
    delete_report as delete_stored_report,
    list_jobs,
    load_job,
    save_job,
    save_report,
)
from app.config import settings
from app.runtime import get_agent, get_store
from app.logger import get_logger
from app.metrics import job_processing_duration_seconds, job_queue_size, job_retries_total
from app.models import JobStatus, ReviewJob, ReviewPerspective
from app.ports.errors import AuditWriteError
from app.ports.review import ContractReviewer
from app.ports.views import StoreWithViews
from app.services import canary as canary_service
from app.services import review_jobs as review_job_service
from app.services import rules as rule_service
from app.services.job_runtime import JobLeaseHeartbeat, calculate_retry_delay
from app.services.job_observability import publish_snapshot, record_claim, record_completion
from app.upload_utils import delete_job_payload, read_job_payload

logger = get_logger("job-execution")
_WORKER_ID = f"service-{uuid.uuid4().hex[:12]}"
_PUBLIC_JOB_FAILURE = "审查任务执行失败"
_PUBLIC_JOB_DEAD_LETTER = "审查任务多次重试后仍失败"


def _cache_job(job: ReviewJob) -> None:
    review_job_service.cache_job(job)

def run_review_job(
    job_id: str,
    data: bytes | None,
    filename: str,
    span_extraction: bool = False,
    review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
    store: StoreWithViews | None = None,
    agent: ContractReviewer | None = None,
    claimed_job: ReviewJob | None = None,
) -> None:
    store = cast(StoreWithViews, store or get_store())
    agent = agent or get_agent()
    job = claimed_job
    claimed_with_lease = job is not None
    if job is None and hasattr(store.views.jobs, "claim_job"):
        job = store.views.jobs.claim_job(job_id, _WORKER_ID, settings.job_lease_seconds)
        claimed_with_lease = job is not None
    if job is None and not hasattr(store.views.jobs, "claim_job"):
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
    record_claim(job, tenant_id)
    _cache_job(job)
    job.status = JobStatus.RUNNING
    job.updated_at = datetime.now(timezone.utc)
    if not claimed_with_lease:
        save_job(job, store=store)
    lease_guarded = hasattr(store.views.jobs, "heartbeat_job") and hasattr(store.views.jobs, "update_job_if_owner")
    heartbeat: JobLeaseHeartbeat | None = None
    if lease_guarded:
        heartbeat = JobLeaseHeartbeat(
            store,
            job_id,
            worker_id,
            settings.job_lease_seconds,
        )
        heartbeat.start()
    metrics.worker_inflight_jobs.labels(tenant_id=tenant_id).inc()
    inflight_active = True
    try:
        perspective = job.review_perspective if job.review_perspective else ReviewPerspective(review_perspective)
        rule_service.sync_rule_state(agent, store)
        if (
            isinstance(agent, ContractReviewAgent)
            and getattr(agent.review, "__func__", None) is ContractReviewAgent.review
            and job.payload_path
            and Path(job.payload_path).is_file()
        ):
            contract_id = (
                store.views.contracts.get_contract_for_task(job_id)
                if hasattr(store.views.contracts, "get_contract_for_task") else None
            )
            contract = store.views.contracts.get_contract(contract_id) if contract_id and hasattr(store.views.contracts, "get_contract") else None
            report = agent.review_task(
                job_id, job.payload_path, job.filename or filename,
                use_span_extraction=job.use_span_extraction,
                review_perspective=perspective,
                contract_id=contract_id or "",
                user_id=contract.user_id if contract is not None else "",
                store=store,
            )
        else:
            review_data = data if data is not None else read_job_payload(job.payload_path or "")
            report = agent.review(
                review_data,
                job.filename or filename,
                use_span_extraction=job.use_span_extraction if job else span_extraction,
                review_perspective=perspective,
            )
        if lease_guarded and (
            (heartbeat is not None and heartbeat.ownership_lost.is_set())
            or not store.views.jobs.heartbeat_job(job_id, worker_id, settings.job_lease_seconds)
        ):
            logger.warning("任务所有权已转移，丢弃旧 worker 结果: %s", job_id)
            api_state.JOBS.pop(job_id, None)
            return
        job.status = JobStatus.SUCCEEDED
        job.completed_at = datetime.now(timezone.utc)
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
        atomic_completion = getattr(store.views.reports, "complete_job_with_report_and_audit", None)
        transactional_completion = lease_guarded and (
            callable(atomic_completion) or hasattr(store.views.reports, "complete_job_with_report")
        )
        if transactional_completion:
            try:
                if callable(atomic_completion):
                    completed = atomic_completion(
                        job, report, worker_id, completion_audits
                    )
                else:
                    completed = store.views.reports.complete_job_with_report(job, report, worker_id)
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
                completed = store.views.jobs.update_job_if_owner(job, worker_id)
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
        # The lease ends at the committed transition, before ancillary cleanup
        # and canary observation. A long post-processing stall is a poll stall.
        if heartbeat is not None:
            heartbeat.stop()
        metrics.worker_inflight_jobs.labels(tenant_id=tenant_id).dec()
        inflight_active = False
        record_completion(job, tenant_id)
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
        job.completed_at = now if job.status in {JobStatus.FAILED, JobStatus.DEAD_LETTER} else None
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
            atomic_update = getattr(store.views.jobs, "update_job_if_owner_with_audit", None)
            if lease_guarded and callable(atomic_update):
                updated = atomic_update(
                    job,
                    worker_id,
                    audit_record(action, "job", job.job_id, audit_detail),
                )
                audit_committed = bool(updated)
            else:
                updated = store.views.jobs.update_job_if_owner(job, worker_id) if lease_guarded else True
        except Exception:  # noqa: BLE001
            logger.exception("任务失败状态写入失败: %s", job_id)
            updated = False
        if updated:
            if not lease_guarded:
                save_job(job, store=store)
            record_completion(job, tenant_id)
            if job.status == JobStatus.QUEUED:
                job_retries_total.labels(tenant_id=tenant_id).inc()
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
        if inflight_active:
            metrics.worker_inflight_jobs.labels(tenant_id=tenant_id).dec()


def _delete_job_payload_safely(
    path: str | None,
    *,
    store: StoreWithViews | None = None,
    job_id: str | None = None,
    cleanup_id: str | None = None,
) -> bool:
    try:
        delete_job_payload(path)
    except Exception:  # noqa: BLE001
        logger.exception("任务载荷清理失败: %s", path)
        if store is not None and cleanup_id:
            fail = getattr(store.views.jobs, "fail_job_payload_cleanup", None)
            if callable(fail):
                try:
                    fail(cleanup_id, "filesystem unlink failed")
                except Exception:  # noqa: BLE001
                    logger.exception("任务载荷清理失败状态写入失败: %s", cleanup_id)
        return False
    if store is not None and path and job_id:
        mark_cleaned = getattr(store.views.jobs, "mark_terminal_job_payload_cleaned", None)
        if callable(mark_cleaned):
            try:
                mark_cleaned(job_id, path)
            except Exception:  # noqa: BLE001
                logger.exception("任务载荷清理标记失败: job=%s path=%s", job_id, path)
    if store is not None and cleanup_id:
        complete = getattr(store.views.jobs, "complete_job_payload_cleanup", None)
        if callable(complete):
            try:
                complete(cleanup_id)
            except Exception:  # noqa: BLE001
                logger.exception("任务载荷清理队列确认失败: %s", cleanup_id)
    return True


def _schedule_inline_retry(job: ReviewJob, store: StoreWithViews, agent: ContractReviewer) -> None:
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


def _delete_report_safely(report_id: str, store: StoreWithViews) -> None:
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
    store: StoreWithViews | None = None,
    agent: ContractReviewer | None = None,
    worker_id: str = _WORKER_ID,
) -> int:
    """Run persisted queued/running jobs once.

    This is intentionally framework-agnostic so it can later be called by a CLI,
    scheduler, or a dedicated worker process.
    """
    store = cast(StoreWithViews, store or get_store())
    agent = agent or get_agent()
    limit = max(0, limit)
    _reconcile_terminal_job_payloads(store)
    _purge_expired_dead_letters(store)
    if hasattr(store.views.jobs, "sweep_exhausted_jobs"):
        store.views.jobs.sweep_exhausted_jobs()
    if hasattr(store.views.jobs, "claim_jobs"):
        processed = 0
        while processed < limit:
            candidates = store.views.jobs.claim_jobs(1, worker_id, settings.job_lease_seconds)
            metrics.worker_last_poll_timestamp_seconds.labels(tenant_id=getattr(store, "tenant_id", "default")).set(time.time())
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
        metrics.worker_last_poll_timestamp_seconds.labels(tenant_id=getattr(store, "tenant_id", "default")).set(time.time())
    for job in candidates:
        run_review_job(
            job.job_id,
            None,
            job.filename,
            job.use_span_extraction,
            job.review_perspective,
            store,
            agent,
            job if hasattr(store.views.jobs, "claim_jobs") else None,
        )
    _refresh_job_queue_metrics(store)
    return len(candidates)


def _refresh_job_queue_metrics(store: StoreWithViews) -> None:
    counts: dict[str, int]
    tenant_id = getattr(store, "tenant_id", "default")
    snapshot_getter = getattr(store.views.jobs, "get_job_queue_snapshot", None)
    if callable(snapshot_getter):
        try:
            snapshot = store.views.jobs.get_job_queue_snapshot()
            counts = {status: snapshot[status] for status in ("queued", "running", "dead_letter")}
            publish_snapshot(snapshot, tenant_id)
        except Exception:  # noqa: BLE001 - stale data stays stale, never publishes a fake zero.
            logger.exception("任务队列快照读取失败: tenant=%s", tenant_id)
            metrics.job_queue_snapshot_errors_total.labels(tenant_id=tenant_id).inc()
            return
        for status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.DEAD_LETTER):
            job_queue_size.labels(tenant_id=tenant_id, status=status.value).set(counts[status.value])
        return
    counter = getattr(store.views.jobs, "count_jobs_by_status", None)
    if callable(counter):
        counts = counter()
    else:
        counts = {}
        for job in list_jobs(store=store):
            counts[job.status.value] = counts.get(job.status.value, 0) + 1
    tenant_id = getattr(store, "tenant_id", "default")
    for status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.DEAD_LETTER):
        job_queue_size.labels(tenant_id=tenant_id, status=status.value).set(
            counts.get(status.value, 0)
        )


def _reconcile_terminal_job_payloads(store: StoreWithViews, *, limit: int = 100) -> int:
    """Retry cleanup for terminal job payloads left by a prior filesystem error."""
    cleaned = 0
    list_cleanups = getattr(store.views.jobs, "list_job_payload_cleanups", None)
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
    list_payloads = getattr(store.views.jobs, "list_terminal_job_payloads", None)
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


def _purge_expired_dead_letters(store: StoreWithViews) -> None:
    before = datetime.now(timezone.utc) - timedelta(
        days=settings.job_dead_letter_retention_days
    )
    atomic_purge = getattr(store.views.jobs, "purge_expired_dead_letter_jobs_with_audit", None)
    if callable(atomic_purge):
        template = audit_record(
            "job.retention_purged",
            "job",
            "",
            {"retention_days": settings.job_dead_letter_retention_days},
        )
        rows = atomic_purge(before, template)
    else:
        purge = getattr(store.views.jobs, "purge_expired_dead_letter_jobs", None)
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

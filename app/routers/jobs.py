"""Async review job routes."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile

from app import api_state
from app.api_helpers import audit, list_jobs, load_job, save_job, save_report
from app.auth import require_api_key
from app.config import settings
from app.dependencies import get_agent, get_store
from app.logger import get_logger
from app.models import JobStatus, ReviewJob, ReviewPerspective
from app.upload_utils import delete_job_payload, read_contract_upload, read_job_payload, save_job_payload

logger = get_logger("api")
router = APIRouter(dependencies=[Depends(require_api_key)])


@router.post("/review-jobs", response_model=ReviewJob)
async def create_review_job(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    span_extraction: bool = Form(default=settings.span_extraction_default_enabled),
    review_perspective: ReviewPerspective = Form(default=ReviewPerspective.NEUTRAL),
    store: Any = Depends(get_store),
) -> ReviewJob:
    """创建异步审查任务。"""
    upload = await read_contract_upload(file)

    job = ReviewJob(
        job_id=f"job-{uuid.uuid4().hex[:10]}",
        status=JobStatus.QUEUED,
        filename=upload.filename,
        use_span_extraction=span_extraction,
        review_perspective=review_perspective,
    )
    payload_path = save_job_payload(job.job_id, upload.filename, upload.data)
    job.payload_path = str(payload_path)
    api_state.JOBS[job.job_id] = job
    save_job(job, store=store)
    audit(
        "job.create",
        "job",
        job.job_id,
        {"filename": upload.filename, "review_perspective": review_perspective.value},
        store=store,
    )
    background_tasks.add_task(
        run_review_job,
        job.job_id,
        None,
        upload.filename,
        span_extraction,
        review_perspective,
    )
    return job


@router.get("/review-jobs/{job_id}", response_model=ReviewJob)
def get_review_job(job_id: str, store: Any = Depends(get_store)) -> ReviewJob:
    """查询异步审查任务状态。"""
    job = api_state.JOBS.get(job_id)
    if job is None and hasattr(store, "get_job"):
        job = store.get_job(job_id)
        if job is not None:
            api_state.JOBS[job.job_id] = job
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


def run_review_job(
    job_id: str,
    data: bytes | None,
    filename: str,
    span_extraction: bool = False,
    review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
) -> None:
    job = api_state.JOBS.get(job_id) or load_job(job_id)
    if job is None:
        logger.error("异步审查任务记录不存在,跳过执行: %s", job_id)
        return
    api_state.JOBS[job_id] = job
    job.status = JobStatus.RUNNING
    job.updated_at = datetime.now(timezone.utc)
    save_job(job)
    try:
        review_data = data if data is not None else read_job_payload(job.payload_path or "")
        perspective = job.review_perspective if job.review_perspective else ReviewPerspective(review_perspective)
        report = get_agent().review(
            review_data,
            filename,
            use_span_extraction=span_extraction,
            review_perspective=perspective,
        )
        save_report(report)
        job.status = JobStatus.SUCCEEDED
        job.report_id = report.report_id
        job.updated_at = datetime.now(timezone.utc)
        save_job(job)
        delete_job_payload(job.payload_path)
        audit(
            "job.succeeded",
            "job",
            job.job_id,
            {"report_id": report.report_id, "review_perspective": perspective.value},
        )
        audit(
            "report.create",
            "report",
            report.report_id,
            {"filename": filename, "job_id": job_id, "review_perspective": perspective.value},
        )
    except Exception as e:  # noqa: BLE001
        logger.exception("异步审查任务失败: %s", job_id)
        job.status = JobStatus.FAILED
        job.error = str(e)
        job.updated_at = datetime.now(timezone.utc)
        save_job(job)
        audit("job.failed", "job", job.job_id, {"error": str(e)})


def run_queued_jobs_once(limit: int = 10) -> int:
    """Run persisted queued/running jobs once.

    This is intentionally framework-agnostic so it can later be called by a CLI,
    scheduler, or a dedicated worker process.
    """
    ran = 0
    candidates = list_jobs(status=JobStatus.QUEUED.value) + list_jobs(status=JobStatus.RUNNING.value)
    for job in candidates[: max(0, limit)]:
        run_review_job(job.job_id, None, job.filename, job.use_span_extraction, job.review_perspective)
        ran += 1
    return ran

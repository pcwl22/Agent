"""Async review job routes."""
from __future__ import annotations

from typing import Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    UploadFile,
)
from starlette.concurrency import run_in_threadpool

from app.auth import ActorContext, require_api_key, require_scopes
from app.config import settings
from app.dependencies import get_tenant_agent, get_tenant_store
from app.logger import get_logger
from app.models import ReviewJob, ReviewPerspective
from app.postgres_store import AuditWriteError
from app.services import review_jobs as review_job_service
from app.services.exceptions import (
    ConflictError,
    NotFoundError,
    ServiceError,
    ValidationError,
)
from app.services.job_execution import (
    _delete_job_payload_safely as _delete_job_payload_safely,
    _reconcile_terminal_job_payloads as _reconcile_terminal_job_payloads,
    run_queued_jobs_once as run_queued_jobs_once,
    run_review_job as run_review_job,
)
from app.upload_utils import read_contract_upload

logger = get_logger("api")
router = APIRouter(
    dependencies=[
        Depends(require_api_key),
        Depends(require_scopes("contract:review")),
    ]
)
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
    """HTTP compatibility wrapper around the application service."""
    try:
        return review_job_service.persist_review_job(
            upload, span_extraction, review_perspective, idempotency_key, store, actor_context
        )
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _cache_job(job: ReviewJob) -> None:
    review_job_service.cache_job(job)

@router.get("/review-jobs/{job_id}", response_model=ReviewJob)
def get_review_job(job_id: str, store: Any = Depends(get_tenant_store)) -> ReviewJob:
    """查询异步审查任务状态。"""
    try:
        return review_job_service.get_review_job(job_id, store)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/review-jobs/{job_id}")
def delete_dead_letter_review_job(
    job_id: str,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> dict[str, str]:
    try:
        return review_job_service.delete_dead_letter_job(
            job_id,
            store,
            actor_context,
            cleanup_payload=lambda path: _delete_job_payload_safely(
                path, store=store, cleanup_id=job_id
            ),
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ServiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/review-jobs/{job_id}/retry", response_model=ReviewJob)
def retry_review_job(
    job_id: str,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> ReviewJob:
    try:
        return review_job_service.retry_dead_letter_job(job_id, store, actor_context)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

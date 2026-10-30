"""Tenant-bound contract upload and listing routes."""
from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from app.auth import ActorContext, require_api_key, require_scopes
from app.config import settings
from app.contract_records import ContractListItem, ContractRecord
from app.dependencies import get_tenant_agent, get_tenant_store
from app.models import ReviewPerspective
from app.schemas import CursorPage
from app.services.job_execution import run_review_job
from app.services.review_jobs import persist_review_job
from app.services import reports as report_service
from app.services.exceptions import ConflictError, NotFoundError, ValidationError
from app.ports.errors import AuditWriteError
from app.upload_utils import UploadedContract, read_contract_upload, save_contract_payload


router = APIRouter(
    dependencies=[Depends(require_api_key), Depends(require_scopes("contract:review"))]
)


@router.post("/contracts/upload", response_model=ContractListItem, status_code=201)
async def upload_contract(
    file: UploadFile = File(...),
    actor: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> ContractListItem:
    upload = await read_contract_upload(file)
    if len(upload.filename) > 255:
        raise HTTPException(status_code=400, detail="文件名过长")
    contract_id = str(uuid.uuid4())
    path = await run_in_threadpool(
        save_contract_payload, contract_id, upload.filename, upload.data,
        tenant_id=actor.tenant_id,
    )
    record = ContractRecord(
        contract_id=contract_id,
        tenant_id=actor.tenant_id,
        user_id=actor.actor_id,
        filename=upload.filename,
        file_path=str(path),
        sha256=hashlib.sha256(upload.data).hexdigest(),
    )
    try:
        await run_in_threadpool(store.views.contracts.create_contract, record)
    except Exception:
        Path(path).unlink(missing_ok=True)
        raise
    return ContractListItem.model_validate(record.model_dump())


@router.get("/contracts", response_model=CursorPage[ContractListItem])
def list_contracts(
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    cursor: str | None = Query(default=None, max_length=4096),
    store: Any = Depends(get_tenant_store),
) -> CursorPage[ContractListItem]:
    try:
        return CursorPage[ContractListItem].model_validate(
            store.views.contracts.list_contracts(limit=limit, cursor=cursor)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/contracts/{contract_id}/review", status_code=202)
async def review_uploaded_contract(
    contract_id: str,
    background_tasks: BackgroundTasks,
    review_perspective: ReviewPerspective = ReviewPerspective.NEUTRAL,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    actor: ActorContext = Depends(require_api_key),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> dict[str, str]:
    contract = await run_in_threadpool(store.views.contracts.get_contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="合同不存在")
    path = Path(contract.file_path)
    try:
        payload = await run_in_threadpool(path.read_bytes)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=409, detail="合同文件不存在") from exc
    if hashlib.sha256(payload).hexdigest() != contract.sha256:
        raise HTTPException(status_code=409, detail="合同文件校验失败")
    upload = UploadedContract(
        filename=contract.filename, data=payload, ext=path.suffix.lower()
    )
    try:
        job, created = await run_in_threadpool(
            persist_review_job, upload, False, review_perspective, idempotency_key, store, actor,
            contract_id=contract_id,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if created and settings.job_run_inline:
        background_tasks.add_task(
            run_review_job, job.job_id, None, contract.filename,
            False, review_perspective, store, agent,
        )
    return {"task_id": job.job_id, "status": job.status.value}


@router.get("/contracts/{contract_id}/report", response_model=None)
def get_contract_report(
    contract_id: str,
    format: Literal["json", "markdown", "pdf", "docx"] = "json",
    actor: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> dict[str, Any] | Response:
    if store.views.contracts.get_contract(contract_id) is None:
        raise HTTPException(status_code=404, detail="合同不存在")
    job = store.views.contracts.get_latest_contract_task(contract_id)
    if job is None or job.status.value != "succeeded" or not job.report_id:
        raise HTTPException(status_code=409, detail="最新审查尚未生成报告")
    try:
        if format != "json":
            content, media_type = report_service.export_report(job.report_id, format, store, actor=actor)
            extension = "md" if format == "markdown" else format
            return Response(content, media_type=media_type, headers={
                "Content-Disposition": f'attachment; filename="{quote(job.report_id, safe="")}.{extension}"',
                "Cache-Control": "no-store",
            })
        report = report_service.get_report(job.report_id, store, actor=actor)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {**report.model_dump(mode="json"), "contract_id": contract_id,
            "risks": [finding.model_dump(mode="json") for finding in report.sorted_findings()]}

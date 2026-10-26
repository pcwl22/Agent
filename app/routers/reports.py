"""Report and review routes."""
from __future__ import annotations

import base64
import hashlib
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from app.auth import ActorContext, require_api_key, require_scopes
from app.dependencies import get_tenant_agent, get_tenant_store
from app.logger import get_logger
from app.models import ReviewPerspective, ReviewReport
from app.parser import ContractLimitError
from app.schemas import (
    ClauseUpdate,
    CursorPage,
    ManualFindingCreate,
    PdfDownloadData,
    ReportListItem,
    ReviewStatusUpdate,
)
from app.services import reports as report_service
from app.services.exceptions import (
    CapacityError,
    ConflictError,
    ManualFindingLimitError,
    NotFoundError,
    ValidationError,
)
from app.ports.errors import AuditWriteError
from app.upload_utils import read_contract_upload

logger = get_logger("api")
router = APIRouter(
    dependencies=[
        Depends(require_api_key),
        Depends(require_scopes("contract:review")),
    ]
)


@router.get("/reports", response_model=CursorPage[ReportListItem])
def list_reports(
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    cursor: str | None = Query(default=None, max_length=4096),
    store: Any = Depends(get_tenant_store),
) -> CursorPage[ReportListItem]:
    """列出已持久化的审查报告。"""
    try:
        return report_service.list_reports(store, limit=limit, cursor=cursor)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/review", response_model=ReviewReport)
async def review(
    file: UploadFile = File(...),
    span_extraction: bool = Form(default=False),
    review_perspective: ReviewPerspective = Form(default=ReviewPerspective.NEUTRAL),
    actor_context: ActorContext = Depends(require_api_key),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> ReviewReport:
    """上传合同文件,返回完整审查报告。"""
    upload = await read_contract_upload(file)

    try:
        # 整条审查流水线(规则同步、解析、LLM 逐条款审查、持久化)是同步阻塞的,
        # 可长达数分钟;必须移出事件循环,否则期间整个进程的所有请求都无响应。
        return await run_in_threadpool(
            report_service.review_contract,
            data=upload.data,
            filename=upload.filename,
            span_extraction=span_extraction,
            review_perspective=review_perspective,
            agent=agent,
            store=store,
            actor=actor_context,
        )
    except ContractLimitError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except CapacityError as exc:
        raise HTTPException(
            status_code=429,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except ValueError as exc:
        logger.info("合同解析失败: %s", type(exc).__name__)
        raise HTTPException(status_code=400, detail="合同文件无法解析，请检查文件内容") from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as e:  # noqa: BLE001
        logger.exception("审查失败")
        raise HTTPException(status_code=500, detail="审查失败，请稍后重试") from e


@router.get("/report/{report_id}", response_model=ReviewReport)
def get_report(
    report_id: str,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> ReviewReport:
    """按 id 获取已生成的报告。"""
    try:
        return report_service.get_report(report_id, store, actor=actor_context)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/report/{report_id}")
def delete_report(
    report_id: str,
    actor: ActorContext = Depends(require_scopes("reports:delete")),
    store: Any = Depends(get_tenant_store),
) -> dict[str, str]:
    """删除已持久化的历史报告。"""
    try:
        return report_service.delete_report(report_id, store, actor=actor)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/report/{report_id}/pdf")
def download_report_pdf(
    report_id: str,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> Response:
    """导出审查报告为 PDF 附件下载。"""
    try:
        pdf_bytes = report_service.report_pdf(report_id, store, actor=actor_context)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{report_id}.pdf"'},
    )


@router.get("/report/{report_id}/pdf-data", response_model=PdfDownloadData)
def download_report_pdf_data(
    report_id: str,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> PdfDownloadData:
    """Return an authenticated JSON/Base64 fallback for blocked binary downloads."""
    try:
        pdf_bytes = report_service.report_pdf(report_id, store, actor=actor_context)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return PdfDownloadData(
        filename=f"{report_id}.pdf",
        size=len(pdf_bytes),
        sha256=hashlib.sha256(pdf_bytes).hexdigest(),
        data_base64=base64.b64encode(pdf_bytes).decode("ascii"),
    )


@router.get("/report/{report_id}/contract-docx")
def download_modified_contract_docx(
    report_id: str,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> Response:
    """Export the current reviewed contract text as an editable DOCX draft."""
    try:
        docx_bytes = report_service.modified_contract_docx(
            report_id,
            store,
            actor=actor_context,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=docx_bytes,
        media_type=(
            "application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document"
        ),
        headers={
            "Content-Disposition": (
                f'attachment; filename="{report_id}-modified-contract.docx"'
            )
        },
    )


@router.get("/report/{report_id}/export")
def download_report_export(
    report_id: str,
    format: Literal["markdown", "docx", "pdf"] = "markdown",
    actor: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> Response:
    try:
        content, media_type = report_service.export_report(report_id, format, store, actor=actor)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    extension = "md" if format == "markdown" else format
    return Response(content, media_type=media_type, headers={
        "Content-Disposition": f'attachment; filename="{quote(report_id, safe="")}.{extension}"',
        "Cache-Control": "no-store",
    })


@router.patch("/report/{report_id}/finding/{finding_id}", response_model=ReviewReport)
def update_finding_status(
    report_id: str,
    finding_id: str,
    body: ReviewStatusUpdate,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> ReviewReport:
    """更新某条发现的人工复核状态。"""
    try:
        return report_service.update_finding_status(
            report_id, finding_id, body, store, actor=actor_context
        )
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ManualFindingLimitError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "manual_finding_limit_reached",
                "message": str(exc),
            },
        ) from exc


@router.post("/report/{report_id}/findings", response_model=ReviewReport)
def add_manual_finding(
    report_id: str,
    body: ManualFindingCreate,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> ReviewReport:
    """人工补充 AI/规则未审查到的发现项。"""
    try:
        return report_service.add_manual_finding(
            report_id, body, store, actor=actor_context
        )
    except ManualFindingLimitError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "manual_finding_limit_reached",
                "message": str(exc),
            },
        ) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/report/{report_id}/clause/{clause_id}", response_model=ReviewReport)
def update_clause_text(
    report_id: str,
    clause_id: str,
    body: ClauseUpdate,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> ReviewReport:
    """修改报告中的合同条款文本,并将相关发现标记为已处理。"""
    try:
        return report_service.update_clause_text(
            report_id, clause_id, body, store, actor=actor_context
        )
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

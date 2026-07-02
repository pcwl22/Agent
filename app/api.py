"""
FastAPI 接口层。

设计:
  - 报告写入 JSON 持久化 store,内存 cache 只做加速
  - 上传前做大小/类型校验(护栏,避免解析炸内存)
  - 提供人工复核状态更新接口(产品化的人工确认门)
  - 所有响应即 pydantic 模型,自带 OpenAPI 文档
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel

from app.agent import ContractReviewAgent
from app.auth import require_api_key
from app.config import settings
from app.logger import get_logger
from app.models import AuditLogEntry, JobStatus, ReviewJob, ReviewReport, ReviewStatus
from app.postgres_store import PostgresStore
from app.report_pdf import render_report_pdf
from app.storage import JsonReportStore

logger = get_logger("api")

app = FastAPI(
    title="合同智能审查 Agent",
    description="上传商务合同,自动识别风险条款、缺失必备条款,输出带依据的审查报告。",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 内存 cache。真实持久化由 _STORE 负责,重启后可从磁盘恢复。
_REPORTS: dict[str, ReviewReport] = {}
_JOBS: dict[str, ReviewJob] = {}
_STORE = (
    PostgresStore(settings.database_url)
    if settings.database_url
    else JsonReportStore(settings.report_store_dir)
)

_agent = ContractReviewAgent()

_ALLOWED_EXT = {".pdf", ".docx", ".doc", ".txt"}


# --------------------------------------------------------------------------- #
# 请求/响应模型
# --------------------------------------------------------------------------- #
class ReviewStatusUpdate(BaseModel):
    """更新单条发现的人工复核状态。"""

    status: ReviewStatus


class HealthResponse(BaseModel):
    status: str = "ok"
    llm_enabled: bool
    span_extraction_available: bool
    span_extraction_default_enabled: bool
    auth_enabled: bool
    persistent_store: str


class ReportListItem(BaseModel):
    report_id: str
    contract_name: str
    contract_type: str
    created_at: str
    total_findings: int
    high: int
    medium: int
    low: int
    info: int


# --------------------------------------------------------------------------- #
# 路由
# --------------------------------------------------------------------------- #
@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """健康检查。llm_enabled 反映是否配置了 API key。"""
    return HealthResponse(
        llm_enabled=bool(settings.deepseek_api_key),
        span_extraction_available=bool(settings.deepseek_api_key),
        span_extraction_default_enabled=settings.span_extraction_default_enabled,
        auth_enabled=bool(settings.app_api_key),
        persistent_store=_store_name(),
    )


def _store_name() -> str:
    if isinstance(_STORE, PostgresStore):
        return "postgresql"
    return f"json:{getattr(_STORE, 'root', '')}"


def _audit(action: str, resource_type: str, resource_id: str, detail: dict | None = None) -> None:
    try:
        if hasattr(_STORE, "add_audit"):
            _STORE.add_audit(action, resource_type, resource_id, detail or {})
    except Exception:  # noqa: BLE001
        logger.exception("审计日志写入失败")


def _get_report_or_404(report_id: str) -> ReviewReport:
    report = _REPORTS.get(report_id)
    if report is None:
        report = _load_report(report_id)
        if report is not None:
            _REPORTS[report.report_id] = report
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在或已过期")
    return report


@app.get(
    "/reports",
    response_model=list[ReportListItem],
    dependencies=[Depends(require_api_key)],
)
def list_reports() -> list[ReportListItem]:
    """列出已持久化的审查报告。"""
    reports = {r.report_id: r for r in _list_stored_reports()}
    reports.update(_REPORTS)
    return [
        ReportListItem(
            report_id=r.report_id,
            contract_name=r.contract_name,
            contract_type=r.contract_type,
            created_at=r.created_at.isoformat(),
            total_findings=r.summary.total,
            high=r.summary.high,
            medium=r.summary.medium,
            low=r.summary.low,
            info=r.summary.info,
        )
        for r in sorted(reports.values(), key=lambda item: item.created_at, reverse=True)
    ]


@app.post(
    "/review",
    response_model=ReviewReport,
    dependencies=[Depends(require_api_key)],
)
async def review(
    file: UploadFile = File(...),
    span_extraction: bool = Form(default=settings.span_extraction_default_enabled),
) -> ReviewReport:
    """
    上传合同文件,返回完整审查报告。

    护栏:
      - 扩展名白名单
      - 文件大小上限(settings.max_upload_mb)
    """
    filename = file.filename or "contract"
    ext = Path(filename).suffix.lower()
    if ext not in _ALLOWED_EXT:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型 {ext};支持:{', '.join(sorted(_ALLOWED_EXT))}",
        )

    data = await file.read()
    size_mb = len(data) / (1024 * 1024)
    if size_mb > settings.max_upload_mb:
        raise HTTPException(
            status_code=413,
            detail=f"文件过大 ({size_mb:.1f}MB),上限 {settings.max_upload_mb}MB",
        )
    if not data:
        raise HTTPException(status_code=400, detail="文件为空")

    try:
        report = _agent.review(data, filename, use_span_extraction=span_extraction)
    except Exception as e:  # noqa: BLE001 —— 顶层兜底,返回可读错误
        logger.exception("审查失败")
        raise HTTPException(status_code=500, detail=f"审查失败: {e}") from e

    _REPORTS[report.report_id] = report
    _save_report(report)
    _audit("report.create", "report", report.report_id, {"filename": filename})
    return report


@app.get(
    "/report/{report_id}",
    response_model=ReviewReport,
    dependencies=[Depends(require_api_key)],
)
def get_report(report_id: str) -> ReviewReport:
    """按 id 获取已生成的报告。"""
    report = _get_report_or_404(report_id)
    _audit("report.view", "report", report.report_id)
    return report


@app.get(
    "/report/{report_id}/pdf",
    dependencies=[Depends(require_api_key)],
)
def download_report_pdf(report_id: str) -> Response:
    """
    导出审查报告为 PDF 附件下载。

    产品化的交付物:法务/业务可直接下载、存档、转发。
    """
    report = _get_report_or_404(report_id)
    _audit("report.download_pdf", "report", report.report_id)

    pdf_bytes = render_report_pdf(report)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{report_id}.pdf"',
        },
    )


@app.patch("/report/{report_id}/finding/{finding_id}", response_model=ReviewReport)
def update_finding_status(
    report_id: str,
    finding_id: str,
    body: ReviewStatusUpdate,
    _: None = Depends(require_api_key),
) -> ReviewReport:
    """
    更新某条发现的人工复核状态(确认/忽略/已处理)。

    这是产品化的人工确认门:审查结果需人工核验,系统只做初审。
    """
    report = _get_report_or_404(report_id)

    for f in report.findings:
        if f.id == finding_id:
            f.review_status = body.status
            _REPORTS[report.report_id] = report
            _save_report(report)
            _audit(
                "finding.update_status",
                "finding",
                finding_id,
                {"report_id": report_id, "status": body.status.value},
            )
            return report

    raise HTTPException(status_code=404, detail="发现项不存在")


@app.post(
    "/review-jobs",
    response_model=ReviewJob,
    dependencies=[Depends(require_api_key)],
)
async def create_review_job(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    span_extraction: bool = Form(default=settings.span_extraction_default_enabled),
) -> ReviewJob:
    """创建异步审查任务。"""
    filename = file.filename or "contract"
    ext = Path(filename).suffix.lower()
    if ext not in _ALLOWED_EXT:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型 {ext};支持:{', '.join(sorted(_ALLOWED_EXT))}",
        )
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="文件为空")

    job = ReviewJob(
        job_id=f"job-{uuid.uuid4().hex[:10]}",
        status=JobStatus.QUEUED,
        filename=filename,
    )
    _JOBS[job.job_id] = job
    _save_job(job)
    _audit("job.create", "job", job.job_id, {"filename": filename})
    background_tasks.add_task(_run_review_job, job.job_id, data, filename, span_extraction)
    return job


@app.get(
    "/review-jobs/{job_id}",
    response_model=ReviewJob,
    dependencies=[Depends(require_api_key)],
)
def get_review_job(job_id: str) -> ReviewJob:
    """查询异步审查任务状态。"""
    job = _JOBS.get(job_id)
    if job is None and hasattr(_STORE, "get_job"):
        job = _STORE.get_job(job_id)
        if job is not None:
            _JOBS[job.job_id] = job
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


@app.get(
    "/audit-logs",
    response_model=list[AuditLogEntry],
    dependencies=[Depends(require_api_key)],
)
def list_audit_logs(limit: int = Query(default=50, ge=1, le=500)) -> list[AuditLogEntry]:
    """查看最近审计日志。"""
    if not hasattr(_STORE, "list_audit_logs"):
        return []
    return _STORE.list_audit_logs(limit=limit)


def _run_review_job(
    job_id: str,
    data: bytes,
    filename: str,
    span_extraction: bool = False,
) -> None:
    job = _JOBS[job_id]
    job.status = JobStatus.RUNNING
    job.updated_at = datetime.now(timezone.utc)
    _save_job(job)
    try:
        report = _agent.review(data, filename, use_span_extraction=span_extraction)
        _REPORTS[report.report_id] = report
        _save_report(report)
        job.status = JobStatus.SUCCEEDED
        job.report_id = report.report_id
        job.updated_at = datetime.now(timezone.utc)
        _save_job(job)
        _audit("job.succeeded", "job", job.job_id, {"report_id": report.report_id})
        _audit("report.create", "report", report.report_id, {"filename": filename, "job_id": job_id})
    except Exception as e:  # noqa: BLE001
        logger.exception("异步审查任务失败: %s", job_id)
        job.status = JobStatus.FAILED
        job.error = str(e)
        job.updated_at = datetime.now(timezone.utc)
        _save_job(job)
        _audit("job.failed", "job", job.job_id, {"error": str(e)})


def _save_report(report: ReviewReport) -> None:
    if hasattr(_STORE, "save_report"):
        _STORE.save_report(report)
    else:
        _STORE.save(report)


def _load_report(report_id: str) -> ReviewReport | None:
    if hasattr(_STORE, "get_report"):
        return _STORE.get_report(report_id)
    return _STORE.get(report_id)


def _list_stored_reports() -> list[ReviewReport]:
    if hasattr(_STORE, "list_reports"):
        return _STORE.list_reports()
    return _STORE.list()


def _save_job(job: ReviewJob) -> None:
    if hasattr(_STORE, "save_job"):
        _STORE.save_job(job)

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
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel

from app.agent import ContractReviewAgent, _infer_contract_type
from app.auth import require_api_key
from app.config import settings
from app.logger import get_logger
from app.models import AuditLogEntry, Finding, JobStatus, ReviewJob, ReviewReport, ReviewStatus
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
_DELETED_REPORT_IDS: set[str] = set()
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


class ClauseUpdate(BaseModel):
    text: str
    finding_id: str | None = None


class HealthResponse(BaseModel):
    status: str = "ok"
    llm_enabled: bool
    span_extraction_available: bool
    span_extraction_default_enabled: bool
    span_extraction_provider: str
    span_extraction_local_model: str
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


class RuleListItem(BaseModel):
    id: str
    name: str
    type: str
    finding_type: str
    risk_level: str
    enabled: bool
    reference: str = ""
    suggestion: str = ""
    keywords: list[str] = []
    any_of: list[str] = []
    capture_hint: str = ""
    threshold: float | None = None
    compare: str = ""
    contract_types: list[str] = []


class RuleUpdate(BaseModel):
    enabled: bool | None = None
    name: str | None = None
    risk_level: str | None = None
    reference: str | None = None
    suggestion: str | None = None
    keywords: list[str] | None = None
    any_of: list[str] | None = None
    capture_hint: str | None = None
    threshold: float | None = None
    compare: str | None = None
    contract_types: list[str] | None = None


class RuleVersionSaveRequest(BaseModel):
    message: str = ""


class RuleTestRequest(BaseModel):
    text: str


class RealSampleCreate(BaseModel):
    name: str
    text: str
    expected_rule_ids: list[str] = []
    must_not_hit: list[str] = []
    source_label: str = "manual"


class RealSampleItem(BaseModel):
    sample_id: str
    name: str
    source_label: str
    redacted_text: str
    expected_rule_ids: list[str] = []
    must_not_hit: list[str] = []
    created_at: str


class EvaluationCaseResult(BaseModel):
    file: str
    recall: float
    passed: bool
    matched: list[str]
    missed: list[str]
    violations: list[str]
    unexpected: list[str]


class EvaluationSummary(BaseModel):
    cases: int
    passed: int
    failed: int
    average_recall: float
    missed: int
    violations: int
    unexpected: int
    results: list[EvaluationCaseResult]
    cuad_available: bool
    cuad_documents: int = 0
    cuad_qas: int = 0
    cuad_answers: int = 0
    trend: list[dict[str, Any]] = []


class SecurityPolicyResponse(BaseModel):
    auth_enabled: bool
    tenant_isolation: str
    data_redaction: str
    retention_policy: str
    audit_logging: str


class FeedbackSummary(BaseModel):
    reports: int
    findings: int
    pending: int
    confirmed: int
    dismissed: int
    resolved: int
    span_findings: int
    span_confirmed: int
    span_dismissed: int
    span_average_confidence: float
    rule_confirmed: int
    rule_dismissed: int


class RuleImprovementItem(BaseModel):
    rule_id: str
    title: str
    confirmed: int
    dismissed: int
    resolved: int
    pending: int
    recommendation: str


# --------------------------------------------------------------------------- #
# 路由
# --------------------------------------------------------------------------- #
@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """健康检查。llm_enabled 反映是否配置了 API key。"""
    return HealthResponse(
        llm_enabled=bool(settings.deepseek_api_key),
        span_extraction_available=(
            settings.span_extraction_provider.lower() == "local"
            or bool(settings.deepseek_api_key)
        ),
        span_extraction_default_enabled=settings.span_extraction_default_enabled,
        span_extraction_provider=settings.span_extraction_provider,
        span_extraction_local_model=settings.span_extraction_local_model,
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
    reports = {
        r.report_id: r
        for r in _list_stored_reports()
        if r.report_id not in _DELETED_REPORT_IDS
    }
    reports.update({
        report_id: cached
        for report_id, cached in _REPORTS.items()
        if report_id not in _DELETED_REPORT_IDS
    })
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


@app.get(
    "/rules",
    response_model=list[RuleListItem],
    dependencies=[Depends(require_api_key)],
)
def list_rules() -> list[RuleListItem]:
    """查看当前运行时规则库。"""
    return [RuleListItem(**item) for item in _agent.rule_engine.list_rules()]


@app.patch(
    "/rules/{rule_id}",
    response_model=RuleListItem,
    dependencies=[Depends(require_api_key)],
)
def update_rule(rule_id: str, body: RuleUpdate) -> RuleListItem:
    """运行时启停或编辑规则。当前版本不写回 YAML。"""
    updates: dict[str, Any] = body.model_dump(exclude_unset=True)
    updated = _agent.rule_engine.update_rule(rule_id, updates)
    if updated is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    _audit("rule.update", "rule", rule_id, updates)
    return RuleListItem(**updated)


@app.patch(
    "/report/{report_id}/clause/{clause_id}",
    response_model=ReviewReport,
    dependencies=[Depends(require_api_key)],
)
def update_clause_text(report_id: str, clause_id: str, body: ClauseUpdate) -> ReviewReport:
    """修改报告中的合同条款文本,并将相关发现标记为已处理。"""
    new_text = body.text.strip()
    if not new_text:
        raise HTTPException(status_code=400, detail="条款内容不能为空")

    report = _get_report_or_404(report_id)
    if clause_id == "__append__":
        separator = "\n\n" if report.full_text.strip() else ""
        report.full_text = f"{report.full_text.rstrip()}{separator}{new_text}"

        from app.parser import split_clauses

        report.clauses = split_clauses(report.full_text)
        if body.finding_id:
            for finding in report.findings:
                if finding.id == body.finding_id:
                    finding.review_status = ReviewStatus.RESOLVED
                    finding.metadata["modified_clause"] = {
                        "clause_id": clause_id,
                        "old_text": "",
                        "new_text": new_text,
                    }
                    break
        _REPORTS[report.report_id] = report
        _save_report(report)
        _audit(
            "clause.update",
            "report",
            report_id,
            {"clause_id": clause_id, "finding_id": body.finding_id},
        )
        return report

    clause = next((item for item in report.clauses if item.id == clause_id), None)
    if clause is None:
        raise HTTPException(status_code=404, detail="条款不存在")

    old_text = clause.text
    if 0 <= clause.char_start <= clause.char_end <= len(report.full_text):
        report.full_text = (
            report.full_text[: clause.char_start]
            + new_text
            + report.full_text[clause.char_end :]
        )
    else:
        report.full_text = report.full_text.replace(old_text, new_text, 1)

    from app.parser import split_clauses

    report.clauses = split_clauses(report.full_text)
    if body.finding_id:
        for finding in report.findings:
            if finding.id == body.finding_id:
                finding.review_status = ReviewStatus.RESOLVED
                finding.metadata["modified_clause"] = {
                    "clause_id": clause_id,
                    "old_text": old_text,
                    "new_text": new_text,
                }
                break

    _REPORTS[report.report_id] = report
    _save_report(report)
    _audit(
        "clause.update",
        "report",
        report_id,
        {"clause_id": clause_id, "finding_id": body.finding_id},
    )
    return report


@app.post(
    "/rules/versions",
    dependencies=[Depends(require_api_key)],
)
def save_rule_version(body: RuleVersionSaveRequest) -> dict:
    """保存当前运行时规则为可回滚版本。"""
    version = _agent.rule_engine.save_version(body.message)
    _audit("rule.version.save", "rule_version", version["version_id"], version)
    return version


@app.get(
    "/rules/versions",
    dependencies=[Depends(require_api_key)],
)
def list_rule_versions() -> list[dict]:
    """查看已保存的规则版本。"""
    return _agent.rule_engine.list_versions()


@app.post(
    "/rules/versions/{version_id}/rollback",
    dependencies=[Depends(require_api_key)],
)
def rollback_rule_version(version_id: str) -> dict:
    """回滚运行时规则到指定版本。"""
    result = _agent.rule_engine.rollback_version(version_id)
    if result is None:
        raise HTTPException(status_code=404, detail="规则版本不存在")
    _audit("rule.version.rollback", "rule_version", version_id, result)
    return result


@app.post(
    "/rules/test",
    response_model=list[Finding],
    dependencies=[Depends(require_api_key)],
)
def test_rules(body: RuleTestRequest) -> list[Finding]:
    """用当前规则配置测试一段合同文本。"""
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="测试文本为空")
    findings = _agent.rule_engine.test_text(body.text)
    _audit("rule.test", "rule", "runtime", {"text_length": len(body.text), "findings": len(findings)})
    return findings


@app.get(
    "/evaluation/summary",
    response_model=EvaluationSummary,
    dependencies=[Depends(require_api_key)],
)
def evaluation_summary() -> EvaluationSummary:
    """返回样本评估和 CUAD 数据可用性摘要。"""
    summary = _build_evaluation_summary()
    _record_evaluation_run(summary)
    return summary


@app.post(
    "/evaluation/real-samples",
    response_model=RealSampleItem,
    dependencies=[Depends(require_api_key)],
)
def create_real_sample(body: RealSampleCreate) -> RealSampleItem:
    """登记一条真实合同脱敏评估样本。"""
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="样本文本为空")
    sample = RealSampleItem(
        sample_id=f"real-{uuid.uuid4().hex[:10]}",
        name=body.name.strip() or "未命名真实样本",
        source_label=body.source_label.strip() or "manual",
        redacted_text=_redact_text(body.text),
        expected_rule_ids=body.expected_rule_ids,
        must_not_hit=body.must_not_hit,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    samples = _load_real_samples()
    samples.append(sample.model_dump())
    _real_samples_path().parent.mkdir(parents=True, exist_ok=True)
    _real_samples_path().write_text(
        json.dumps(samples, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _audit(
        "evaluation.real_sample.create",
        "real_sample",
        sample.sample_id,
        {"name": sample.name, "source_label": sample.source_label},
    )
    return sample


@app.get(
    "/evaluation/real-samples",
    response_model=list[RealSampleItem],
    dependencies=[Depends(require_api_key)],
)
def list_real_samples() -> list[RealSampleItem]:
    """列出已登记的真实合同脱敏样本。"""
    return [RealSampleItem.model_validate(item) for item in _load_real_samples()]


@app.get(
    "/evaluation/real-samples/summary",
    response_model=EvaluationSummary,
    dependencies=[Depends(require_api_key)],
)
def real_samples_summary() -> EvaluationSummary:
    """对真实合同脱敏样本运行规则评估。"""
    samples = _load_real_samples()
    return _build_summary_from_cases(samples, include_cuad=False, trend=[])


@app.get(
    "/feedback/summary",
    response_model=FeedbackSummary,
    dependencies=[Depends(require_api_key)],
)
def feedback_summary() -> FeedbackSummary:
    """汇总人工复核反馈,用于规则/Span 持续改进。"""
    reports = _list_stored_reports()
    findings = [finding for report in reports for finding in report.findings]
    status_counts = {
        "pending": 0,
        "confirmed": 0,
        "dismissed": 0,
        "resolved": 0,
    }
    for finding in findings:
        status_counts[finding.review_status.value] = status_counts.get(finding.review_status.value, 0) + 1

    span_findings = [f for f in findings if f.evidence.source_type.value == "span"]
    rule_findings = [f for f in findings if f.evidence.source_type.value == "rule"]
    span_conf = [
        float(f.metadata.get("confidence", 0.0))
        for f in span_findings
        if isinstance(f.metadata.get("confidence"), (int, float))
    ]
    return FeedbackSummary(
        reports=len(reports),
        findings=len(findings),
        pending=status_counts.get("pending", 0),
        confirmed=status_counts.get("confirmed", 0),
        dismissed=status_counts.get("dismissed", 0),
        resolved=status_counts.get("resolved", 0),
        span_findings=len(span_findings),
        span_confirmed=sum(1 for f in span_findings if f.review_status.value == "confirmed"),
        span_dismissed=sum(1 for f in span_findings if f.review_status.value == "dismissed"),
        span_average_confidence=(sum(span_conf) / len(span_conf) if span_conf else 0.0),
        rule_confirmed=sum(1 for f in rule_findings if f.review_status.value == "confirmed"),
        rule_dismissed=sum(1 for f in rule_findings if f.review_status.value == "dismissed"),
    )


@app.get(
    "/feedback/rule-improvements",
    response_model=list[RuleImprovementItem],
    dependencies=[Depends(require_api_key)],
)
def rule_improvements() -> list[RuleImprovementItem]:
    """按人工复核状态汇总规则优化候选。"""
    buckets: dict[str, dict[str, Any]] = {}
    for report in _list_stored_reports():
        for finding in report.findings:
            rule_id = finding.evidence.rule_id
            if not rule_id or finding.evidence.source_type.value == "span":
                continue
            bucket = buckets.setdefault(
                rule_id,
                {
                    "rule_id": rule_id,
                    "title": finding.title,
                    "confirmed": 0,
                    "dismissed": 0,
                    "resolved": 0,
                    "pending": 0,
                },
            )
            bucket[finding.review_status.value] = bucket.get(finding.review_status.value, 0) + 1

    items = []
    for bucket in buckets.values():
        dismissed = int(bucket.get("dismissed", 0))
        confirmed = int(bucket.get("confirmed", 0))
        resolved = int(bucket.get("resolved", 0))
        pending = int(bucket.get("pending", 0))
        if dismissed > confirmed + resolved:
            recommendation = "忽略较多，建议收窄触发条件或降低风险等级"
        elif confirmed + resolved >= 2:
            recommendation = "有效命中较多，建议沉淀为高优先级规则样本"
        else:
            recommendation = "继续积累复核样本"
        items.append(
            RuleImprovementItem(
                rule_id=str(bucket["rule_id"]),
                title=str(bucket["title"]),
                confirmed=confirmed,
                dismissed=dismissed,
                resolved=resolved,
                pending=pending,
                recommendation=recommendation,
            )
        )
    return sorted(items, key=lambda item: (item.dismissed, item.confirmed + item.resolved), reverse=True)[:20]


@app.get(
    "/security/policy",
    response_model=SecurityPolicyResponse,
    dependencies=[Depends(require_api_key)],
)
def security_policy() -> SecurityPolicyResponse:
    """返回当前企业试点安全策略状态。"""
    return SecurityPolicyResponse(
        auth_enabled=bool(settings.app_api_key),
        tenant_isolation="single_tenant_workspace",
        data_redaction="report_export_and_logs_should_use_redacted_text",
        retention_policy="local_reports_retained_until_operator_deletes",
        audit_logging="enabled_when_store_supports_audit_logs",
    )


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


@app.delete(
    "/report/{report_id}",
    dependencies=[Depends(require_api_key)],
)
def delete_report(report_id: str) -> dict[str, str]:
    """删除已持久化的历史报告。"""
    cached = _REPORTS.pop(report_id, None)
    deleted = _delete_report(report_id)
    _DELETED_REPORT_IDS.add(report_id)
    _delete_jobs_for_report(report_id)
    if not deleted and cached is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    _audit("report.delete", "report", report_id)
    return {"status": "deleted", "report_id": report_id}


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


def _delete_report(report_id: str) -> bool:
    if hasattr(_STORE, "delete_report"):
        return bool(_STORE.delete_report(report_id))
    if hasattr(_STORE, "delete"):
        return bool(_STORE.delete(report_id))
    return False


def _delete_jobs_for_report(report_id: str) -> None:
    for job_id, job in list(_JOBS.items()):
        if job.report_id == report_id:
            _JOBS.pop(job_id, None)
    if hasattr(_STORE, "delete_jobs_for_report"):
        _STORE.delete_jobs_for_report(report_id)


def _save_job(job: ReviewJob) -> None:
    if hasattr(_STORE, "save_job"):
        _STORE.save_job(job)


def _build_evaluation_summary() -> EvaluationSummary:
    root = Path(__file__).resolve().parent.parent
    eval_path = root / "eval" / "eval_set.json"
    samples_dir = root / "samples"
    cases = json.loads(eval_path.read_text(encoding="utf-8")).get("cases", [])
    cases = cases + _synthetic_eval_cases()
    return _build_summary_from_cases(
        cases,
        samples_dir=samples_dir,
        include_cuad=True,
        trend=_load_evaluation_trend(limit=12),
    )


def _build_summary_from_cases(
    cases: list[dict],
    *,
    samples_dir: Path | None = None,
    include_cuad: bool = True,
    trend: list[dict[str, Any]] | None = None,
) -> EvaluationSummary:
    root = Path(__file__).resolve().parent.parent
    results: list[EvaluationCaseResult] = []
    for case in cases:
        if "text" in case or "redacted_text" in case:
            full_text = case.get("text") or case.get("redacted_text") or ""
        else:
            if samples_dir is None:
                raise ValueError("samples_dir is required for file-based evaluation cases")
            path = samples_dir / case["file"]
            full_text = path.read_text(encoding="utf-8")
        case_name = case.get("file") or case.get("name") or case.get("sample_id", "sample")
        contract_type, _ = _infer_contract_type(case_name, full_text)
        findings = _agent.rule_engine.test_text(full_text, contract_type=contract_type)
        hit = {finding.evidence.rule_id for finding in findings if finding.evidence.rule_id}
        expected = set(case.get("expected_rule_ids", []))
        must_not = set(case.get("must_not_hit", []))
        matched = expected & hit
        missed = expected - hit
        violations = must_not & hit
        unexpected = hit - expected - must_not
        recall = len(matched) / len(expected) if expected else 1.0
        results.append(
            EvaluationCaseResult(
                file=case_name,
                recall=recall,
                passed=not missed and not violations,
                matched=sorted(matched),
                missed=sorted(missed),
                violations=sorted(violations),
                unexpected=sorted(unexpected),
            )
        )

    cuad_path = root / "data" / "external" / "cuad" / "CUADv1.json"
    cuad_stats = {"documents": 0, "qas": 0, "answers": 0}
    if include_cuad and cuad_path.exists():
        from app.cuad import dataset_stats, load_cuad

        cuad_stats = dataset_stats(load_cuad(cuad_path))

    case_count = len(results)
    passed = sum(1 for result in results if result.passed)
    return EvaluationSummary(
        cases=case_count,
        passed=passed,
        failed=case_count - passed,
        average_recall=(
            sum(result.recall for result in results) / case_count if case_count else 0.0
        ),
        missed=sum(len(result.missed) for result in results),
        violations=sum(len(result.violations) for result in results),
        unexpected=sum(len(result.unexpected) for result in results),
        results=results,
        cuad_available=include_cuad and cuad_path.exists(),
        cuad_documents=int(cuad_stats.get("documents", 0)),
        cuad_qas=int(cuad_stats.get("qas", 0)),
        cuad_answers=int(cuad_stats.get("answers", 0)),
        trend=trend or [],
    )


def _synthetic_eval_cases() -> list[dict]:
    """Generate deterministic synthetic samples for broader rule regression."""
    base_safe = (
        "甲方与乙方签订本合同。服务内容为软件开发与维护。合同价款为人民币100000元。"
        "乙方应在30日内完成交付。任一方违约应承担直接损失。争议提交北京仲裁委员会。"
        "双方应对商业秘密承担保密义务。不可抗力导致迟延的,双方互不承担责任。"
        "合同期限为一年。"
    )
    base_safe += (
        "乙方应维持与服务风险相匹配的商业责任保险,并按甲方要求提交有效保单或保险凭证。"
        "甲方有权在合理提前通知后检查与本合同履行相关的记录和账簿,乙方应配合审计。"
    )
    scenarios = [
        ("long_payment", "甲方应在收到发票后90日内付款。", ["R-PATTERN-PAYMENT-CYCLE"]),
        ("penalty", "任何逾期付款应按每日50%支付违约金。", ["R-PATTERN-PENALTY-RATE"]),
        ("unlimited", "乙方应对甲方全部损失承担无限连带责任。", ["R-PATTERN-UNLIMITED-LIABILITY"]),
        ("ip_assignment", "乙方在履约中形成的全部知识产权归甲方所有。", ["R-PATTERN-IP-ASSIGNMENT"]),
        ("exclusive", "乙方不得向任何第三方提供类似服务,双方合作具有排他性。", ["R-PATTERN-EXCLUSIVE"]),
        ("no_termination", "合同期限内乙方不得单方解除本合同。", ["R-PATTERN-NO-TERMINATION"]),
        ("auto_renew", "期限届满前未书面通知的,本合同自动续期一年。", ["R-PATTERN-AUTO-RENEW"]),
        ("unilateral_change", "甲方有权单方调整服务范围和费用标准。", ["R-PATTERN-UNILATERAL-CHANGE"]),
        ("vague_time", "乙方应尽快完成上线。", ["R-PATTERN-VAGUE-TIME"]),
    ]
    cases: list[dict] = []
    for idx in range(45):
        name, clause, expected = scenarios[idx % len(scenarios)]
        extra = scenarios[(idx * 3 + 1) % len(scenarios)]
        use_two = idx % 4 == 0
        expected_ids = expected + (extra[2] if use_two else [])
        text = base_safe + clause + (extra[1] if use_two else "")
        cases.append(
            {
                "file": f"synthetic_{idx + 1:02d}_{name}.txt",
                "text": text,
                "expected_rule_ids": sorted(set(expected_ids)),
                "must_not_hit": [],
            }
        )
    return cases


def _evaluation_runs_path() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "evaluation_runs.json"


def _real_samples_path() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "real_eval_samples.json"


def _load_real_samples() -> list[dict[str, Any]]:
    path = _real_samples_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def _redact_text(text: str) -> str:
    """Mask common sensitive fields before storing real-contract samples."""
    redacted = text
    redacted = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[邮箱]", redacted)
    redacted = re.sub(r"1[3-9]\d{9}", "[手机号]", redacted)
    redacted = re.sub(r"\b\d{15}(\d{2}[0-9Xx])?\b", "[证件号]", redacted)
    redacted = re.sub(r"(人民币|¥|￥)\s?\d+(?:\.\d+)?", r"\1[金额]", redacted)
    redacted = re.sub(r"\d+(?:\.\d+)?\s?(万元|元|人民币)", r"[金额]\1", redacted)
    return redacted


def _load_evaluation_trend(limit: int = 12) -> list[dict[str, Any]]:
    path = _evaluation_runs_path()
    if not path.exists():
        return []
    try:
        runs = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return list(reversed(runs[-limit:]))


def _record_evaluation_run(summary: EvaluationSummary) -> None:
    path = _evaluation_runs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    runs = list(reversed(summary.trend))
    runs.append(
        {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "cases": summary.cases,
            "passed": summary.passed,
            "failed": summary.failed,
            "average_recall": summary.average_recall,
            "missed": summary.missed,
            "violations": summary.violations,
            "unexpected": summary.unexpected,
        }
    )
    path.write_text(
        json.dumps(runs[-100:], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

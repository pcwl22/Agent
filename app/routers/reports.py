"""Report and review routes."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from app.api_helpers import (
    audit,
    delete_jobs_for_report,
    delete_report as delete_stored_report,
    get_report_or_404,
    list_stored_reports,
    save_report,
)
from app.auth import require_api_key
from app.config import settings
from app.dependencies import get_agent, get_store
from app.logger import get_logger
from app.models import Evidence, Finding, ReviewPerspective, ReviewReport, ReviewStatus, RiskSummary, SourceType
from app.parser import split_clauses
from app.report_pdf import render_report_pdf
from app.schemas import ClauseUpdate, ManualFindingCreate, ReportListItem, ReviewStatusUpdate
from app.upload_utils import read_contract_upload

logger = get_logger("api")
router = APIRouter(dependencies=[Depends(require_api_key)])


@router.get("/reports", response_model=list[ReportListItem])
def list_reports(store: Any = Depends(get_store)) -> list[ReportListItem]:
    """列出已持久化的审查报告。"""
    reports = {r.report_id: r for r in list_stored_reports(store=store)}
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


@router.post("/review", response_model=ReviewReport)
async def review(
    file: UploadFile = File(...),
    span_extraction: bool = Form(default=settings.span_extraction_default_enabled),
    review_perspective: ReviewPerspective = Form(default=ReviewPerspective.NEUTRAL),
    agent: Any = Depends(get_agent),
    store: Any = Depends(get_store),
) -> ReviewReport:
    """上传合同文件,返回完整审查报告。"""
    upload = await read_contract_upload(file)

    try:
        report = agent.review(
            upload.data,
            upload.filename,
            use_span_extraction=span_extraction,
            review_perspective=review_perspective,
        )
    except Exception as e:  # noqa: BLE001
        logger.exception("审查失败")
        raise HTTPException(status_code=500, detail=f"审查失败: {e}") from e

    save_report(report, store=store)
    audit(
        "report.create",
        "report",
        report.report_id,
        {"filename": upload.filename, "review_perspective": review_perspective.value},
        store=store,
    )
    return report


@router.get("/report/{report_id}", response_model=ReviewReport)
def get_report(report_id: str, store: Any = Depends(get_store)) -> ReviewReport:
    """按 id 获取已生成的报告。"""
    report = get_report_or_404(report_id, store=store)
    audit("report.view", "report", report.report_id, store=store)
    return report


@router.delete("/report/{report_id}")
def delete_report(report_id: str, store: Any = Depends(get_store)) -> dict[str, str]:
    """删除已持久化的历史报告。"""
    deleted = delete_stored_report(report_id, store=store)
    delete_jobs_for_report(report_id, store=store)
    if not deleted:
        raise HTTPException(status_code=404, detail="报告不存在")
    audit("report.delete", "report", report_id, store=store)
    return {"status": "deleted", "report_id": report_id}


@router.get("/report/{report_id}/pdf")
def download_report_pdf(report_id: str, store: Any = Depends(get_store)) -> Response:
    """导出审查报告为 PDF 附件下载。"""
    report = get_report_or_404(report_id, store=store)
    audit("report.download_pdf", "report", report.report_id, store=store)

    pdf_bytes = render_report_pdf(report)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{report_id}.pdf"'},
    )


@router.patch("/report/{report_id}/finding/{finding_id}", response_model=ReviewReport)
def update_finding_status(
    report_id: str,
    finding_id: str,
    body: ReviewStatusUpdate,
    store: Any = Depends(get_store),
) -> ReviewReport:
    """更新某条发现的人工复核状态。"""
    report = get_report_or_404(report_id, store=store)
    for finding in report.findings:
        if finding.id == finding_id:
            finding.review_status = body.status
            save_report(report, store=store)
            audit(
                "finding.update_status",
                "finding",
                finding_id,
                {"report_id": report_id, "status": body.status.value},
                store=store,
            )
            return report
    raise HTTPException(status_code=404, detail="发现项不存在")


@router.post("/report/{report_id}/findings", response_model=ReviewReport)
def add_manual_finding(
    report_id: str,
    body: ManualFindingCreate,
    store: Any = Depends(get_store),
) -> ReviewReport:
    """人工补充 AI/规则未审查到的发现项。"""
    title = body.title.strip()
    detail = body.detail.strip()
    if not title:
        raise HTTPException(status_code=400, detail="发现标题不能为空")
    if not detail:
        raise HTTPException(status_code=400, detail="问题说明不能为空")

    report = get_report_or_404(report_id, store=store)
    clause_id = body.clause_id.strip() if body.clause_id else None
    if clause_id and not any(clause.id == clause_id for clause in report.clauses):
        raise HTTPException(status_code=404, detail="关联条款不存在")

    finding = Finding(
        id=_next_manual_finding_id(report),
        finding_type=body.finding_type,
        risk_level=body.risk_level,
        title=title,
        detail=detail,
        suggestion=body.suggestion.strip(),
        clause_id=clause_id,
        evidence=Evidence(
            source_type=SourceType.MANUAL,
            reference="人工补充发现",
            quote=(body.quote.strip() if body.quote else None),
        ),
        metadata={"manual": True},
        review_status=body.review_status,
    )
    report.findings.append(finding)
    report.summary = RiskSummary.from_findings(report.findings)
    save_report(report, store=store)
    audit(
        "finding.manual_create",
        "finding",
        finding.id,
        {"report_id": report_id, "risk_level": body.risk_level.value, "clause_id": clause_id},
        store=store,
    )
    return report


@router.patch("/report/{report_id}/clause/{clause_id}", response_model=ReviewReport)
def update_clause_text(
    report_id: str,
    clause_id: str,
    body: ClauseUpdate,
    store: Any = Depends(get_store),
) -> ReviewReport:
    """修改报告中的合同条款文本,并将相关发现标记为已处理。"""
    new_text = body.text.strip()
    if not new_text:
        raise HTTPException(status_code=400, detail="条款内容不能为空")

    report = get_report_or_404(report_id, store=store)
    if clause_id == "__append__":
        separator = "\n\n" if report.full_text.strip() else ""
        report.full_text = f"{report.full_text.rstrip()}{separator}{new_text}"
        report.clauses = split_clauses(report.full_text)
        if body.finding_id:
            _mark_finding_resolved(report, body.finding_id, clause_id, "", new_text)
        _persist_clause_update(report, report_id, clause_id, body.finding_id, store)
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

    report.clauses = split_clauses(report.full_text)
    if body.finding_id:
        _mark_finding_resolved(report, body.finding_id, clause_id, old_text, new_text)
    _persist_clause_update(report, report_id, clause_id, body.finding_id, store)
    return report


def _next_manual_finding_id(report: ReviewReport) -> str:
    existing = {finding.id for finding in report.findings}
    index = len(report.findings) + 1
    while True:
        candidate = f"f-{index:03d}"
        if candidate not in existing:
            return candidate
        index += 1


def _mark_finding_resolved(
    report: ReviewReport,
    finding_id: str,
    clause_id: str,
    old_text: str,
    new_text: str,
) -> None:
    for finding in report.findings:
        if finding.id == finding_id:
            finding.review_status = ReviewStatus.RESOLVED
            finding.metadata["modified_clause"] = {
                "clause_id": clause_id,
                "old_text": old_text,
                "new_text": new_text,
            }
            break


def _persist_clause_update(
    report: ReviewReport,
    report_id: str,
    clause_id: str,
    finding_id: str | None,
    store: Any,
) -> None:
    save_report(report, store=store)
    audit(
        "clause.update",
        "report",
        report_id,
        {"clause_id": clause_id, "finding_id": finding_id},
        store=store,
    )

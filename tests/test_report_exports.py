"""Current-report exports, attention scoring, and latest-task selection."""
from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone

import pdfplumber
import pytest
from docx import Document
from fastapi.testclient import TestClient

from app.api import app
from app.contract_records import ContractRecord
from app.dependencies import set_store_override
from app.models import (
    Evidence, Finding, FindingType, JobStatus, LegalBasis, PipelineStatus,
    ReviewJob, ReviewReport, ReviewStatus, RiskLevel, RiskSummary, SourceType,
)
from app.storage import InMemoryStore, JsonReportStore
from app.tools.export_tools import render_report_docx, render_report_markdown, render_report_pdf


def sample_report():
    findings = [Finding(
        id=f"finding-{level.value}", finding_type=FindingType.RISKY_CLAUSE,
        risk_level=level, title=f"付款风险 {level.value}", detail="付款期限需要复核",
        suggestion="约定付款时点", evidence=Evidence(source_type=SourceType.RULE, quote="付款期限为九十日"),
        legal_basis=[LegalBasis(source="示例财务制度", section="第三条", excerpt="付款应在六十日内完成。")],
    ) for level in (RiskLevel.LOW, RiskLevel.HIGH, RiskLevel.MEDIUM, RiskLevel.INFO)]
    return ReviewReport(
        report_id="report-export", contract_name="测试采购合同", full_text="付款期限为九十日",
        findings=findings, summary=RiskSummary.from_findings(findings), pipeline_status=PipelineStatus.COMPLETE,
    )


def test_attention_score_tracks_review_state_and_is_not_trusted_on_load():
    report = sample_report()
    assert report.risk_score == 38
    report.findings[1].review_status = ReviewStatus.DISMISSED
    report.findings[2].review_status = ReviewStatus.RESOLVED
    assert report.risk_score == 3
    report.findings[0].review_status = ReviewStatus.CONFIRMED
    payload = report.model_dump(mode="json")
    payload["risk_score"] = 100
    assert ReviewReport.model_validate(payload).risk_score == 3
    report.findings = [sample_report().findings[1].model_copy(deep=True) for _ in range(6)]
    assert report.risk_score == 100
    for status in (PipelineStatus.DEGRADED, PipelineStatus.FAILED, PipelineStatus.LEGACY_UNKNOWN):
        report.pipeline_status = status
        assert report.risk_score is None
        assert report.model_dump()["risk_score"] is None


def test_exports_preserve_legal_basis_current_status_and_completeness():
    report = sample_report()
    report.findings[1].review_status = ReviewStatus.DISMISSED
    markdown = render_report_markdown(report)
    document = Document(io.BytesIO(render_report_docx(report)))
    docx_text = "\n".join([p.text for p in document.paragraphs] + [c.text for t in document.tables for r in t.rows for c in r.cells])
    with pdfplumber.open(io.BytesIO(render_report_pdf(report))) as pdf:
        pdf_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    for content in (markdown, docx_text, pdf_text):
        assert "示例财务制度" in content
        assert "第三条" in content
        assert "付款应在六十日内完成" in content
        assert "误报" in content
        assert "13/100" in content
    assert markdown.index("付款风险 high") < markdown.index("付款风险 low")
    report.pipeline_status = PipelineStatus.DEGRADED
    assert "暂不评分" in render_report_markdown(report)


def test_untrusted_export_content_cannot_inject_markdown_or_docx_xml():
    report = sample_report()
    report.findings[0].title = '<script>alert(1)</script>\n# fake [link](javascript:alert(1))'
    report.findings[0].detail = "content\x00\x0b\ud800<&>"
    markdown = render_report_markdown(report)
    assert "<script>" not in markdown
    assert "\n# fake" not in markdown
    assert "[link](" not in markdown
    document = Document(io.BytesIO(render_report_docx(report)))
    assert "content<&>" in "\n".join(p.text for p in document.paragraphs)


@pytest.fixture(params=["memory", "json"])
def export_store(request, tmp_path):
    store = InMemoryStore() if request.param == "memory" else JsonReportStore(tmp_path / "reports")
    set_store_override(store)
    return store


def attach_report(store):
    store.views.contracts.create_contract(ContractRecord(contract_id="contract-export", tenant_id="default", user_id="tester",
                                         filename="contract.txt", file_path="private.txt", sha256="a" * 64))
    report = sample_report()
    store.views.reports.save_report(report)
    now = datetime.now(timezone.utc)
    store.views.jobs.save_job(ReviewJob(job_id="job-old", filename="contract.txt", status=JobStatus.SUCCEEDED,
                            report_id=report.report_id, created_at=now - timedelta(seconds=5)))
    store.views.contracts.link_contract_task("contract-export", "job-old")
    return report


def test_contract_report_formats_use_latest_saved_edits_and_are_audited(export_store):
    report = attach_report(export_store)
    with TestClient(app) as client:
        response = client.get("/contracts/contract-export/report")
        assert response.status_code == 200
        assert response.json()["risk_score"] == 38
        assert response.json()["risks"][0]["risk_level"] == "high"
        assert response.json()["risks"][0]["legal_basis"][0]["source"] == "示例财务制度"
        changed = client.patch(f"/report/{report.report_id}/finding/finding-high", json={"status": "resolved", "expected_revision": 1})
        assert changed.status_code == 200
        assert changed.json()["risk_score"] == 13
        for format, media in (("markdown", "text/markdown"), ("docx", "application/vnd.openxmlformats"), ("pdf", "application/pdf")):
            for path in ("/contracts/contract-export/report", f"/report/{report.report_id}/export"):
                downloaded = client.get(path, params={"format": format})
                assert downloaded.status_code == 200
                assert downloaded.headers["content-type"].startswith(media)
                assert downloaded.headers["cache-control"] == "no-store"
                assert "attachment" in downloaded.headers["content-disposition"]
                if format == "markdown":
                    assert "已处理" in downloaded.text
                    assert "13/100" in downloaded.text
        assert client.get("/contracts/contract-export/report?format=html").status_code == 422
        assert client.get("/report/missing/export?format=docx").status_code == 404
    actions = {entry.action for entry in export_store.views.audit.list_audit_logs()}
    assert {"report.download_markdown", "report.download_docx", "report.download_pdf", "report.view"} <= actions


def test_newer_task_blocks_old_report_and_drives_contract_list(export_store):
    attach_report(export_store)
    with TestClient(app) as client:
        item = client.get("/contracts").json()["items"][0]
        assert item["latest_task_id"] == "job-old"
        assert item["status"] == "completed"
        assert not {"tenant_id", "user_id", "file_path", "sha256"} & item.keys()
        newer = ReviewJob(job_id="job-new", filename="contract.txt", status=JobStatus.QUEUED)
        export_store.views.jobs.save_job(newer)
        export_store.views.contracts.link_contract_task("contract-export", newer.job_id)
        for status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.DEAD_LETTER, JobStatus.FAILED):
            newer.status = status
            export_store.views.jobs.save_job(newer)
            for format in ("json", "markdown", "pdf", "docx"):
                assert client.get("/contracts/contract-export/report", params={"format": format}).status_code == 409
            item = client.get("/contracts").json()["items"][0]
            assert item["latest_task_id"] == "job-new"
            assert item["task_status"] == status.value
            assert item["report_id"] is None
        newer.status, newer.report_id = JobStatus.SUCCEEDED, "missing-report"
        export_store.views.jobs.save_job(newer)
        assert client.get("/contracts/contract-export/report").status_code == 404
        assert client.get("/contracts/missing/report").status_code == 404

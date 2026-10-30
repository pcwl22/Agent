"""
PDF 报告导出测试 (TDD)。

对应 docs/specs/spec_pdf_export.md 的验收标准 A1-A8。

验证策略:不做字节级比对(含时间戳,不确定),而是:
  - 断言 PDF 魔数 %PDF
  - 用 pdfplumber 读回渲染出的 PDF,断言关键中文文本真的渲染进去了
  - 边界:空报告、字段缺失、幂等
"""
from __future__ import annotations

import base64
import hashlib

import io

import pdfplumber
import pytest
from docx import Document
from fastapi.testclient import TestClient

from app.models import (
    Clause,
    Evidence,
    Finding,
    FindingType,
    ReviewReport,
    RiskLevel,
    RiskSummary,
    SourceType,
    TraceStep,
)
from app.report_pdf import render_report_pdf


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
def _sample_report() -> ReviewReport:
    """一份包含各风险等级、规则+LLM 双来源发现的完整报告。"""
    findings = [
        Finding(
            id="f-001",
            finding_type=FindingType.RISKY_CLAUSE,
            risk_level=RiskLevel.HIGH,
            title="付款周期超过 60 天",
            detail="合同约定付款周期为 90 天,超过公司政策上限 60 天。",
            suggestion="将付款周期修改为不超过 60 天。",
            clause_id="c-003",
            evidence=Evidence(
                source_type=SourceType.RULE,
                rule_id="R-PATTERN-PAYMENT-CYCLE",
                reference="内部财务政策 3.2 条",
                quote="付款周期为 90 天",
            ),
        ),
        Finding(
            id="f-002",
            finding_type=FindingType.MISSING_CLAUSE,
            risk_level=RiskLevel.MEDIUM,
            title="缺失保密条款",
            detail="合同未包含保密义务约定。",
            suggestion="补充保密条款,明确双方保密义务与期限。",
            clause_id=None,
            evidence=Evidence(
                source_type=SourceType.RULE,
                rule_id="R-PRESENCE-CONFIDENTIAL",
                reference="必备条款清单",
                quote=None,
            ),
        ),
        Finding(
            id="f-003",
            finding_type=FindingType.COMPLIANCE,
            risk_level=RiskLevel.LOW,
            title="最终解释权格式条款",
            detail="'本公司拥有最终解释权'涉嫌无效格式条款。",
            suggestion="删除或修改该表述。",
            clause_id="c-008",
            evidence=Evidence(
                source_type=SourceType.LLM,
                rule_id=None,
                reference="《民法典》第496条",
                quote="本公司拥有最终解释权",
            ),
        ),
    ]
    return ReviewReport(
        report_id="rpt-test01",
        contract_name="设备采购合同",
        full_text="第一条 ... 第三条 付款周期为 90 天 ...",
        clauses=[
            Clause(id="c-003", index=3, heading="第三条 付款方式",
                   text="付款周期为 90 天", char_start=10, char_end=20),
        ],
        findings=findings,
        summary=RiskSummary.from_findings(findings),
        trace=[
            TraceStep(step="parse", detail="提取正文 1200 字", duration_ms=12.3),
            TraceStep(step="llm_review", detail="LLM 发现 8 项", duration_ms=3400.0),
        ],
    )


def _pdf_text(data: bytes) -> str:
    """读回 PDF 全部文本,用于断言中文渲染。"""
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


# --------------------------------------------------------------------------- #
# A1: 输出为合法 PDF 字节
# --------------------------------------------------------------------------- #
def test_render_returns_pdf_bytes():
    data = render_report_pdf(_sample_report())
    assert isinstance(data, bytes)
    assert len(data) > 0
    assert data[:4] == b"%PDF"


# --------------------------------------------------------------------------- #
# A2: 中文标题/合同名真的渲染进去了
# --------------------------------------------------------------------------- #
def test_pdf_contains_chinese_text():
    data = render_report_pdf(_sample_report())
    text = _pdf_text(data)
    assert "合同智能审查报告" in text
    assert "设备采购合同" in text
    # 发现标题也应出现
    assert "付款周期超过 60 天" in text or "付款周期" in text


# --------------------------------------------------------------------------- #
# A3: 空报告不崩,仍是合法 PDF
# --------------------------------------------------------------------------- #
def test_empty_report_renders():
    empty = ReviewReport(
        report_id="rpt-empty",
        contract_name="空合同",
        full_text="",
        clauses=[],
        findings=[],
        summary=RiskSummary(),
        trace=[],
    )
    data = render_report_pdf(empty)
    assert data[:4] == b"%PDF"
    assert len(data) > 0


# --------------------------------------------------------------------------- #
# A4: 发现的可选字段缺失(quote/rule_id/clause_id 为 None)不崩
# --------------------------------------------------------------------------- #
def test_finding_missing_optional_fields():
    f = Finding(
        id="f-001",
        finding_type=FindingType.AMBIGUOUS,
        risk_level=RiskLevel.INFO,
        title="表述模糊",
        detail="某处表述不清。",
        suggestion="建议明确。",
        clause_id=None,
        evidence=Evidence(source_type=SourceType.LLM),  # rule_id/reference/quote 全 None
    )
    report = ReviewReport(
        report_id="rpt-min",
        contract_name="最小合同",
        full_text="x",
        clauses=[],
        findings=[f],
        summary=RiskSummary.from_findings([f]),
        trace=[],
    )
    data = render_report_pdf(report)
    assert data[:4] == b"%PDF"


# --------------------------------------------------------------------------- #
# A5: 风险概览数字与 summary 一致(文本可见)
# --------------------------------------------------------------------------- #
def test_summary_counts_rendered():
    report = _sample_report()
    data = render_report_pdf(report)
    text = _pdf_text(data)
    # summary: high=1 medium=1 low=1 total=3
    assert report.summary.high == 1
    assert report.summary.total == 3
    # 概览区应出现合计数字
    assert "3" in text


# --------------------------------------------------------------------------- #
# A6: 字体注册幂等,多次调用不报错
# --------------------------------------------------------------------------- #
def test_render_idempotent_font():
    report = _sample_report()
    d1 = render_report_pdf(report)
    d2 = render_report_pdf(report)
    d3 = render_report_pdf(report)
    for d in (d1, d2, d3):
        assert d[:4] == b"%PDF"


# --------------------------------------------------------------------------- #
# A7 & A8: API 端点
# --------------------------------------------------------------------------- #
@pytest.fixture
def client():
    from app.api import app
    from app import dependencies

    dependencies.get_store().views.reports.save_report(_sample_report())
    return TestClient(app)


def test_api_pdf_endpoint_ok(client):
    resp = client.get("/report/rpt-test01/pdf")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content[:4] == b"%PDF"
    assert "attachment" in resp.headers.get("content-disposition", "")


def test_api_pdf_endpoint_not_found(client):
    resp = client.get("/report/does-not-exist/pdf")
    assert resp.status_code == 404


def test_api_pdf_data_endpoint_ok(client):
    resp = client.get("/report/rpt-test01/pdf-data")

    assert resp.status_code == 200
    payload = resp.json()
    restored = base64.b64decode(payload["data_base64"])
    assert payload["schema_version"] == 1
    assert payload["filename"] == "rpt-test01.pdf"
    assert payload["media_type"] == "application/pdf"
    assert payload["size"] == len(restored)
    assert payload["sha256"] == hashlib.sha256(restored).hexdigest()
    assert restored[:4] == b"%PDF"


def test_api_pdf_data_endpoint_not_found(client):
    resp = client.get("/report/does-not-exist/pdf-data")
    assert resp.status_code == 404


def test_api_modified_contract_docx_contains_current_report_text(client):
    resp = client.get("/report/rpt-test01/contract-docx")

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    document = Document(io.BytesIO(resp.content))
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    assert _sample_report().full_text in text


def test_api_modified_contract_docx_not_found(client):
    resp = client.get("/report/does-not-exist/contract-docx")

    assert resp.status_code == 404

"""Render current report content consistently without model calls or disk writes."""
from __future__ import annotations

import html
import io
import re

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from app.contract_export import render_modified_contract_docx  # noqa: F401
from app.models import ReviewReport
from app.report_pdf import render_report_pdf  # noqa: F401

RISK_LABELS = {"high": "高危", "medium": "中危", "low": "低危", "info": "提示"}
STATUS_LABELS = {"pending": "待复核", "confirmed": "确认风险", "dismissed": "误报", "resolved": "已处理"}
PIPELINE_LABELS = {"complete": "完整", "degraded": "部分步骤降级，需人工复核", "failed": "未完成", "legacy_unknown": "历史报告，执行完整性未知"}
SCORE_DESCRIPTION = "风险关注分 0–100，越高越需关注；待复核/确认的高危计 25、中危计 10、低危计 3，累计封顶 100。误报和已处理项不计分。"


def _text(value: object) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", "", str(value or ""))


def _md(value: object) -> str:
    return re.sub(r"([\\`*_{}\[\]()#+.!|>\-])", r"\\\1", html.escape(_text(value))).replace("\n", "  \n")


def _overview(report: ReviewReport) -> list[tuple[str, str]]:
    return [
        ("合同名称", report.contract_name), ("报告编号", report.report_id),
        ("报告修订", str(report.revision)), ("合同类型", report.contract_type),
        ("审查视角", {"neutral": "中立", "party_a": "甲方", "party_b": "乙方"}[report.review_perspective.value]),
        ("生成时间", report.created_at.isoformat()),
        ("执行状态", PIPELINE_LABELS[report.pipeline_status.value]),
        ("风险关注分", f"{report.risk_score}/100" if report.risk_score is not None else "暂不评分：审查未完整执行"),
        ("发现数量", f"共 {len(report.findings)} 项；高危 {report.summary.high} / 中危 {report.summary.medium} / 低危 {report.summary.low} / 提示 {report.summary.info}"),
    ]


def render_report_markdown(report: ReviewReport) -> str:
    lines = ["# 合同智能审查报告", "", "## 基本信息", ""]
    lines.extend(f"- **{label}**：{_md(value)}" for label, value in _overview(report))
    lines.extend(["", SCORE_DESCRIPTION, "", "## 风险与修改建议", ""])
    if not report.findings:
        lines.append("本次执行未记录发现。" if report.risk_score is None else "本次审查未发现风险，请结合合同背景复核。")
    for index, finding in enumerate(report.sorted_findings(), 1):
        lines.extend([f"### {index}. {_md(finding.title)}", "",
                      f"{RISK_LABELS[finding.risk_level.value]} · {STATUS_LABELS[finding.review_status.value]}", "",
                      f"**问题说明**：{_md(finding.detail)}", "", f"**修改建议**：{_md(finding.suggestion)}", ""])
        if finding.evidence.quote:
            lines.extend([f"**合同原文**：{_md(finding.evidence.quote)}", ""])
        if finding.evidence.reference:
            lines.extend([f"**规则依据**：{_md(finding.evidence.reference)}", ""])
        for basis in finding.legal_basis:
            lines.extend([f"**法律与制度依据**：{_md(basis.source)} / {_md(basis.section)}", "", _md(basis.excerpt), ""])
    return "\n".join(lines).rstrip() + "\n"


def render_report_docx(report: ReviewReport) -> bytes:
    document = Document()
    section = document.sections[0]
    section.top_margin = section.bottom_margin = Cm(2)
    section.left_margin = section.right_margin = Cm(2.2)
    for name in ("Normal", "Title", "Heading 1", "Heading 2"):
        style = document.styles[name]
        style.font.name = "Microsoft YaHei"
        style.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        style.font.color.rgb = RGBColor.from_string("243448")
    document.styles["Normal"].font.size = Pt(10.5)
    document.styles["Normal"].paragraph_format.space_after = Pt(7)
    document.core_properties.title = f"合同审查报告 — {_text(report.contract_name)}"
    document.add_heading("合同智能审查报告", 0)
    document.add_heading("基本信息", 1)
    table = document.add_table(rows=0, cols=2)
    table.style = "Light Shading Accent 1"
    for label, value in _overview(report):
        cells = table.add_row().cells
        cells[0].text, cells[1].text = label, _text(value)
    document.add_paragraph(SCORE_DESCRIPTION)
    document.add_heading("风险与修改建议", 1)
    if not report.findings:
        document.add_paragraph("本次执行未记录发现，请结合执行状态和合同背景复核。")
    for index, finding in enumerate(report.sorted_findings(), 1):
        document.add_heading(f"{index}. {_text(finding.title)}", 2)
        document.add_paragraph(f"{RISK_LABELS[finding.risk_level.value]} · {STATUS_LABELS[finding.review_status.value]}")
        for label, detail in (("问题说明", finding.detail), ("修改建议", finding.suggestion),
                             ("合同原文", finding.evidence.quote), ("规则依据", finding.evidence.reference)):
            if detail:
                paragraph = document.add_paragraph()
                paragraph.add_run(label + "：").bold = True
                paragraph.add_run(_text(detail))
        for basis in finding.legal_basis:
            paragraph = document.add_paragraph()
            paragraph.add_run("法律与制度依据：").bold = True
            paragraph.add_run(_text(f"{basis.source} / {basis.section}\n{basis.excerpt}"))
    footer = section.footer.paragraphs[0]
    footer.add_run("合同智能审查报告 · ")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()

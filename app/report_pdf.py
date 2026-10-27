"""
PDF 审查报告导出 —— 把 ReviewReport 渲染成可交付的 PDF 字节流。

对应 docs/specs/spec_pdf_export.md。

设计要点(企业级,非 demo):
  - 输入 ReviewReport,输出 bytes,不落地文件(由上层决定存哪)。
  - 中文用 reportlab 内置 CID 字体 STSong-Light(UnicodeCIDFont),无需外挂 ttf。
    注册失败时降级 Helvetica 并记日志(不崩)。
  - 字体注册全局幂等,只做一次。
  - 单条发现字段缺失(quote/rule_id/clause_id 为 None)用兜底,不崩。
  - 空报告也能生成合法 PDF。
"""
from __future__ import annotations

import io
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.logger import get_logger
from app.models import PipelineStatus, ReviewReport, RiskLevel, SourceType

logger = get_logger(__name__)

# --------------------------------------------------------------------------- #
# 字体注册(全局幂等)
# --------------------------------------------------------------------------- #
_CJK_FONT = "STSong-Light"
_FALLBACK_FONT = "Helvetica"
_font_ready: bool | None = None  # None=未尝试, True=CJK 可用, False=已降级


def _ensure_font() -> str:
    """注册中文字体,返回可用字体名。幂等:重复调用只注册一次。"""
    global _font_ready
    if _font_ready is True:
        return _CJK_FONT
    if _font_ready is False:
        return _FALLBACK_FONT
    try:
        pdfmetrics.registerFont(UnicodeCIDFont(_CJK_FONT))
        _font_ready = True
        return _CJK_FONT
    except Exception:  # noqa: BLE001
        logger.warning("中文字体 %s 注册失败,降级为 %s(中文可能乱码)",
                       _CJK_FONT, _FALLBACK_FONT)
        _font_ready = False
        return _FALLBACK_FONT


# --------------------------------------------------------------------------- #
# 颜色/文案映射
# --------------------------------------------------------------------------- #
_RISK_COLOR = {
    RiskLevel.HIGH: colors.HexColor("#D32F2F"),
    RiskLevel.MEDIUM: colors.HexColor("#F57C00"),
    RiskLevel.LOW: colors.HexColor("#FBC02D"),
    RiskLevel.INFO: colors.HexColor("#1976D2"),
}
_RISK_LABEL = {
    RiskLevel.HIGH: "高危",
    RiskLevel.MEDIUM: "中危",
    RiskLevel.LOW: "低危",
    RiskLevel.INFO: "提示",
}
_SOURCE_LABEL = {
    SourceType.RULE: "规则库",
    SourceType.LLM: "AI 判断(需复核)",
    SourceType.HYBRID: "规则+AI",
    SourceType.SPAN: "Span 抽取",
    SourceType.MANUAL: "人工补充",
}


def _esc(text) -> str:
    """转义 Paragraph 的 XML 特殊字符,None 兜底为空串。"""
    if text is None:
        return ""
    s = str(text)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #
def render_report_pdf(report: ReviewReport) -> bytes:
    """把审查报告渲染为 PDF 字节流。不抛异常导致上层崩溃。"""
    font = _ensure_font()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        topMargin=18 * mm, bottomMargin=18 * mm,
        leftMargin=18 * mm, rightMargin=18 * mm,
        title=f"合同审查报告 {report.report_id}",
    )

    styles = _build_styles(font)
    story = []
    story += _title_block(report, styles)
    story += _meta_block(report, styles, font)
    story += _integrity_block(report, styles)
    story += _summary_block(report, styles, font)
    story += _findings_block(report, styles, font)
    story += _trace_block(report, styles, font)

    doc.build(story, onFirstPage=_footer(font), onLaterPages=_footer(font))
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# 样式
# --------------------------------------------------------------------------- #
def _build_styles(font: str) -> dict:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "cn_title", parent=base["Title"], fontName=font,
            fontSize=20, leading=26, alignment=TA_CENTER, spaceAfter=4,
        ),
        "h2": ParagraphStyle(
            "cn_h2", parent=base["Heading2"], fontName=font,
            fontSize=13, leading=18, spaceBefore=10, spaceAfter=6,
            textColor=colors.HexColor("#222222"),
        ),
        "body": ParagraphStyle(
            "cn_body", parent=base["Normal"], fontName=font,
            fontSize=9.5, leading=14,
        ),
        "small": ParagraphStyle(
            "cn_small", parent=base["Normal"], fontName=font,
            fontSize=8, leading=11, textColor=colors.HexColor("#666666"),
        ),
        "finding_title": ParagraphStyle(
            "cn_ft", parent=base["Normal"], fontName=font,
            fontSize=11, leading=15, spaceBefore=2,
        ),
    }


# --------------------------------------------------------------------------- #
# 各区块
# --------------------------------------------------------------------------- #
def _title_block(report: ReviewReport, styles) -> list:
    return [
        Paragraph("合同智能审查报告", styles["title"]),
        Paragraph("AI 初审 · 需人工复核", styles["small"]),
        Spacer(1, 6),
        HRFlowable(width="100%", thickness=1, color=colors.HexColor("#CCCCCC")),
        Spacer(1, 6),
    ]


def _meta_block(report: ReviewReport, styles, font: str) -> list:
    created = report.created_at
    created_str = created.strftime("%Y-%m-%d %H:%M") if isinstance(created, datetime) else str(created)
    rows = [
        ["合同名称", _esc(report.contract_name), "合同类型", _esc(report.contract_type)],
        ["报告编号", _esc(report.report_id), "生成时间", created_str],
        [
            "规则版本",
            _esc(report.rule_version or "—"),
            "规则 Revision",
            _esc(report.rule_revision if report.rule_revision is not None else "—"),
        ],
    ]
    t = Table(rows, colWidths=[22 * mm, 62 * mm, 22 * mm, 46 * mm])
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F5F5F5")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#F5F5F5")),
        ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#555555")),
        ("TEXTCOLOR", (2, 0), (2, -1), colors.HexColor("#555555")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#DDDDDD")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
    ]))
    return [t, Spacer(1, 4)]


def _integrity_block(report: ReviewReport, styles) -> list:
    if report.pipeline_status == PipelineStatus.COMPLETE:
        return []
    if report.pipeline_status == PipelineStatus.FAILED:
        message = "本次审查未完成，不能作为完整法律审查结果使用。"
    elif report.pipeline_status == PipelineStatus.DEGRADED:
        steps = "、".join(report.degraded_steps) or "部分步骤"
        message = f"本次审查发生降级（{steps}），请人工复核后再使用。"
    else:
        message = "该历史报告缺少执行完整性信息，建议重新审查。"
    return [
        Paragraph(f'<font color="#B91C1C"><b>{_esc(message)}</b></font>', styles["body"]),
        Spacer(1, 4),
    ]


def _summary_block(report: ReviewReport, styles, font: str) -> list:
    s = report.summary
    header = ["高危", "中危", "低危", "提示", "合计"]
    values = [str(s.high), str(s.medium), str(s.low), str(s.info), str(s.total)]
    t = Table([header, values], colWidths=[30 * mm] * 5)
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("FONTSIZE", (0, 0), (-1, 0), 9),
        ("FONTSIZE", (0, 1), (-1, 1), 14),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TEXTCOLOR", (0, 0), (0, 0), _RISK_COLOR[RiskLevel.HIGH]),
        ("TEXTCOLOR", (1, 0), (1, 0), _RISK_COLOR[RiskLevel.MEDIUM]),
        ("TEXTCOLOR", (2, 0), (2, 0), _RISK_COLOR[RiskLevel.LOW]),
        ("TEXTCOLOR", (3, 0), (3, 0), _RISK_COLOR[RiskLevel.INFO]),
        ("TEXTCOLOR", (0, 1), (0, 1), _RISK_COLOR[RiskLevel.HIGH]),
        ("TEXTCOLOR", (1, 1), (1, 1), _RISK_COLOR[RiskLevel.MEDIUM]),
        ("TEXTCOLOR", (2, 1), (2, 1), _RISK_COLOR[RiskLevel.LOW]),
        ("TEXTCOLOR", (3, 1), (3, 1), _RISK_COLOR[RiskLevel.INFO]),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#FAFAFA")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#DDDDDD")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    score = f"{report.risk_score}/100" if report.risk_score is not None else "暂不评分（执行不完整）"
    return [Paragraph("风险概览", styles["h2"]),
            Paragraph(f"风险关注分：{score}。高危 25、中危 10、低危 3，封顶 100；误报及已处理项不计分。", styles["small"]),
            Spacer(1, 4), t, Spacer(1, 4)]


def _findings_block(report: ReviewReport, styles, font: str) -> list:
    story = [Paragraph("审查发现", styles["h2"])]
    findings = report.sorted_findings()
    if not findings:
        story.append(Paragraph("未发现明显风险项。", styles["body"]))
        return story

    for i, f in enumerate(findings, start=1):
        risk = f.risk_level
        badge = _RISK_LABEL.get(risk, "?")
        color = _RISK_COLOR.get(risk, colors.grey)
        title_line = (
            f'<font color="#{color.hexval()[2:]}"><b>[{badge}]</b></font> '
            f'{i}. {_esc(f.title)}'
        )
        story.append(Paragraph(title_line, styles["finding_title"]))

        # 元信息行:类型 / 关联条款 / 复核状态
        clause = f.clause_id or "—"
        meta = (
            f"类型: {_esc(f.finding_type.value)} · "
            f"关联条款: {_esc(clause)} · "
            f"复核状态: {_esc(f.review_status.value)}"
        )
        story.append(Paragraph(meta, styles["small"]))
        story.append(Paragraph(f"<b>问题:</b> {_esc(f.detail)}", styles["body"]))
        story.append(Paragraph(f"<b>建议:</b> {_esc(f.suggestion)}", styles["body"]))

        # 依据来源
        ev = f.evidence
        src = _SOURCE_LABEL.get(ev.source_type, _esc(getattr(ev.source_type, "value", "")))
        parts = [f"来源: {src}"]
        if ev.rule_id:
            parts.append(f"规则: {_esc(ev.rule_id)}")
        if ev.reference:
            parts.append(f"依据: {_esc(ev.reference)}")
        story.append(Paragraph(" · ".join(parts), styles["small"]))
        if ev.quote:
            story.append(Paragraph(f"原文: 「{_esc(ev.quote)}」", styles["small"]))
        for basis in f.legal_basis:
            story.append(Paragraph(f"<b>法律与制度依据:</b> {_esc(basis.source)} / {_esc(basis.section)}", styles["body"]))
            story.append(Paragraph(_esc(basis.excerpt), styles["body"]))

        story.append(Spacer(1, 3))
        story.append(HRFlowable(width="100%", thickness=0.4,
                                color=colors.HexColor("#EEEEEE")))
        story.append(Spacer(1, 4))
    return story


def _trace_block(report: ReviewReport, styles, font: str) -> list:
    if not report.trace:
        return []
    story = [Paragraph("执行轨迹", styles["h2"])]
    rows = [["步骤", "详情", "耗时(ms)"]]
    for step in report.trace:
        dur = "" if step.duration_ms is None else f"{step.duration_ms:.1f}"
        rows.append([_esc(step.step), _esc(step.detail), dur])
    t = Table(rows, colWidths=[28 * mm, 100 * mm, 24 * mm])
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F5F5F5")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#DDDDDD")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return story + [t]


# --------------------------------------------------------------------------- #
# 页脚(页码 + 免责声明)
# --------------------------------------------------------------------------- #
def _footer(font: str):
    def draw(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 7.5)
        canvas.setFillColor(colors.HexColor("#999999"))
        canvas.drawString(
            18 * mm, 10 * mm,
            "本报告由 AI 初审生成,不构成法律意见,需人工复核。",
        )
        canvas.drawRightString(
            A4[0] - 18 * mm, 10 * mm, f"第 {doc.page} 页",
        )
        canvas.restoreState()
    return draw

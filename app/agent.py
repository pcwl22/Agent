"""
合同审查 Agent —— 编排器

把各模块串成一条可观测的流水线,这是单 Agent 的"大脑":

    解析 → 条款切分 → 规则引擎(确定性护栏)
         → LLM 审查(语义判断) → 去重合并 → 风险汇总 → 报告

设计要点:
  - 每一步都写入 trace,保证全链路可观测、可复现(产品化的可信基础)
  - 规则引擎与 LLM 的发现分别标注来源(rule / llm),互为补充
  - 对同一条款、同类问题做去重,避免规则与 LLM 重复报同一风险
  - 任何单步失败都被捕获并记入 trace,不让整条流水线崩溃(优雅降级)
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path

from app import parser
from app.cuad_span_extractor import CUADSpanExtraction, CUADSpanExtractor
from app.llm_reviewer import LLMReviewer
from app.logger import get_logger
from app.models import (
    Clause,
    Evidence,
    Finding,
    FindingType,
    ReviewReport,
    ReviewStatus,
    RiskLevel,
    RiskSummary,
    SourceType,
    TraceStep,
)
from app.rule_engine import RuleEngine

logger = get_logger(__name__)

_RULES_PATH = Path(__file__).resolve().parent.parent / "rules" / "general_commercial"

SPAN_EXTRACTION_CATEGORIES = [
    {
        "category": "Price Restrictions",
        "label": "价格限制证据",
        "question": "Highlight price restriction language that should be reviewed by a lawyer.",
    },
    {
        "category": "Termination For Convenience",
        "label": "任意解除证据",
        "question": "Highlight termination for convenience language that should be reviewed by a lawyer.",
    },
    {
        "category": "Most Favored Nation",
        "label": "最惠条款证据",
        "question": "Highlight most favored nation language that should be reviewed by a lawyer.",
    },
    {
        "category": "Non Compete",
        "label": "竞业限制证据",
        "question": "Highlight non-compete language that should be reviewed by a lawyer.",
    },
]


class ContractReviewAgent:
    """合同审查 Agent。一次实例化,可复用于多次审查。"""

    def __init__(self, rules_path: str | Path = _RULES_PATH):
        self.rule_engine = RuleEngine(rules_path)
        self.llm_reviewer = LLMReviewer()
        self.span_extractor = CUADSpanExtractor()

    # ------------------------------------------------------------------ #
    # 对外主入口
    # ------------------------------------------------------------------ #
    def review(
        self,
        data: bytes,
        filename: str,
        *,
        use_span_extraction: bool = False,
    ) -> ReviewReport:
        """
        审查一份合同(从原始字节开始),返回完整报告。

        data     : 上传文件的原始字节
        filename : 原始文件名(用于判断类型与展示)
        """
        report_id = f"rpt-{uuid.uuid4().hex[:8]}"
        trace: list[TraceStep] = []
        logger.info("开始审查合同: %s (report_id=%s)", filename, report_id)

        # 1) 解析文本 --------------------------------------------------- #
        full_text = self._step(
            trace, "parse", lambda: parser.extract_text_from_bytes(data, filename),
            summary=lambda r: f"提取正文 {len(r)} 字",
        )
        if not full_text or not full_text.strip():
            trace.append(TraceStep(step="parse", detail="未能提取到有效文本,审查终止"))
            return ReviewReport(
                report_id=report_id, contract_name=filename,
                full_text="", clauses=[], findings=[],
                summary=RiskSummary(), trace=trace,
            )

        # 2) 条款切分 --------------------------------------------------- #
        clauses: list[Clause] = self._step(
            trace, "split", lambda: parser.split_clauses(full_text),
            summary=lambda r: f"切分出 {len(r)} 个条款",
        )

        # 3) 规则引擎(确定性护栏) ------------------------------------- #
        rule_findings: list[Finding] = self._step(
            trace, "rule_engine", lambda: self.rule_engine.run(full_text, clauses),
            summary=lambda r: f"规则命中 {len(r)} 项",
            default=[],
        )

        # 4) LLM 审查(语义判断) --------------------------------------- #
        llm_findings, llm_meta = self._step(
            trace, "llm_review", lambda: self.llm_reviewer.review_clauses(clauses),
            summary=lambda r: (
                f"LLM 发现 {len(r[0])} 项 "
                f"(审查 {r[1].get('reviewed', 0)} 条款, "
                f"重试 {r[1].get('retries', 0)} 次, "
                f"降级 {r[1].get('degraded', False)})"
            ),
            default=([], {"degraded": True}),
        )

        # 5) Span 抽取模型(可选证据定位) -------------------------------- #
        if use_span_extraction:
            span_findings, span_meta = self._step(
                trace,
                "span_extraction",
                lambda: self._run_span_extraction(full_text, clauses),
                summary=lambda r: (
                    f"Span 抽取生成 {r[1].get('findings', 0)} 条证据 "
                    f"(类别 {r[1].get('categories', 0)}, "
                    f"可用 {r[1].get('enabled', False)})"
                ),
                default=([], {"enabled": False, "findings": 0, "categories": 0}),
            )
        else:
            span_findings = []
            trace.append(TraceStep(step="span_extraction", detail="未选择 Span 抽取模型,跳过证据定位"))

        # 6) 去重合并 --------------------------------------------------- #
        merged = self._step(
            trace, "merge",
            lambda: self._merge_findings(rule_findings, span_findings, llm_findings),
            summary=lambda r: f"合并去重后共 {len(r)} 项发现",
            default=rule_findings + span_findings + llm_findings,
        )

        # 7) 汇总 ------------------------------------------------------- #
        summary = RiskSummary.from_findings(merged)
        trace.append(TraceStep(
            step="summarize",
            detail=(
                f"高危 {summary.high} / 中危 {summary.medium} / "
                f"低危 {summary.low} / 提示 {summary.info}"
            ),
        ))

        report = ReviewReport(
            report_id=report_id,
            contract_name=filename,
            full_text=full_text,
            clauses=clauses,
            findings=merged,
            summary=summary,
            trace=trace,
        )
        logger.info(
            "审查完成: %s 共 %d 项发现 (高危 %d)",
            report_id, summary.total, summary.high,
        )
        return report

    # ------------------------------------------------------------------ #
    # Span 抽取
    # ------------------------------------------------------------------ #
    def _run_span_extraction(
        self,
        full_text: str,
        clauses: list[Clause],
    ) -> tuple[list[Finding], dict]:
        """运行 CUAD 风格 Span 抽取,将可定位证据转换为待复核发现。"""
        if not self.span_extractor.enabled:
            return [], {
                "enabled": False,
                "categories": 0,
                "spans": 0,
                "findings": 0,
            }

        findings: list[Finding] = []
        span_count = 0
        for spec in SPAN_EXTRACTION_CATEGORIES:
            extraction = self.span_extractor.extract(
                context=full_text,
                category=spec["category"],
                question=spec["question"],
            )
            span_count += len(extraction.spans)
            findings.extend(
                _span_extraction_to_findings(
                    extraction=extraction,
                    label=spec["label"],
                    clauses=clauses,
                    start_index=len(findings) + 1,
                )
            )

        return findings, {
            "enabled": True,
            "categories": len(SPAN_EXTRACTION_CATEGORIES),
            "spans": span_count,
            "findings": len(findings),
        }

    # ------------------------------------------------------------------ #
    # 去重合并
    # ------------------------------------------------------------------ #
    @staticmethod
    def _merge_findings(
        rule_findings: list[Finding],
        span_findings: list[Finding],
        llm_findings: list[Finding],
    ) -> list[Finding]:
        """
        合并规则发现与 LLM 发现,并去重。

        去重策略:规则发现优先(确定性、有法规依据)。当 LLM 发现与某条规则发现
        指向"同一条款 + 同一类型"时,视为重复,丢弃 LLM 的那条,避免报告冗余。

        重新分配连续 id,保证报告内 id 唯一有序。
        """
        merged: list[Finding] = list(rule_findings) + list(span_findings)

        # 已被规则覆盖的 (clause_id, finding_type) 组合
        covered = {
            (f.clause_id, f.finding_type)
            for f in rule_findings
            if f.clause_id is not None
        }

        for f in llm_findings:
            key = (f.clause_id, f.finding_type)
            if f.clause_id is not None and key in covered:
                continue  # 与规则发现重复,跳过
            merged.append(f)

        # 排序:先按风险严重度降序,规则来源在同级中靠前(更可信)
        merged.sort(
            key=lambda x: (
                x.risk_level.weight,
                1 if x.evidence.source_type == SourceType.RULE else 0,
            ),
            reverse=True,
        )

        # 重新编号
        for i, f in enumerate(merged, start=1):
            f.id = f"f-{i:03d}"
        return merged

    # ------------------------------------------------------------------ #
    # 单步执行封装:计时 + trace + 异常隔离
    # ------------------------------------------------------------------ #
    def _step(self, trace, name, fn, summary, default=None):
        """
        执行一个流水线步骤:记录耗时、写 trace、隔离异常。

        任一步失败时返回 default(若提供)并记入 trace,不让整条流水线崩溃。
        default 为 None 且失败时,异常向上抛出(用于不可恢复的关键步骤,如解析)。
        """
        t0 = time.perf_counter()
        try:
            result = fn()
            dur = (time.perf_counter() - t0) * 1000
            trace.append(TraceStep(step=name, detail=summary(result), duration_ms=round(dur, 1)))
            return result
        except Exception as e:  # noqa: BLE001
            dur = (time.perf_counter() - t0) * 1000
            logger.exception("步骤 %s 失败", name)
            trace.append(TraceStep(
                step=name,
                detail=f"执行失败: {type(e).__name__}: {e}",
                duration_ms=round(dur, 1),
            ))
            if default is not None:
                return default
            raise


def _span_extraction_to_findings(
    *,
    extraction: CUADSpanExtraction,
    label: str,
    clauses: list[Clause],
    start_index: int,
) -> list[Finding]:
    findings: list[Finding] = []
    for offset, span in enumerate(extraction.spans):
        clause_id = _clause_id_for_span(clauses, span.answer_start)
        findings.append(
            Finding(
                id=f"span-{start_index + offset:03d}",
                finding_type=FindingType.SPAN_EVIDENCE,
                risk_level=RiskLevel.INFO,
                title=label,
                detail=(
                    f"Span 抽取模型在「{extraction.category}」类别下定位到相关证据。"
                    f"置信度 {span.confidence:.2f}。{span.rationale}"
                ).strip(),
                suggestion="请结合业务立场复核该证据片段,必要时转为正式风险项或补充规则。",
                clause_id=clause_id,
                evidence=Evidence(
                    source_type=SourceType.SPAN,
                    rule_id=extraction.category,
                    reference=f"Span 抽取模型 / CUAD: {extraction.category}",
                    quote=span.text,
                ),
                review_status=ReviewStatus.PENDING,
            )
        )
    return findings


def _clause_id_for_span(clauses: list[Clause], answer_start: int) -> str | None:
    if answer_start < 0:
        return None
    for clause in clauses:
        if clause.char_start <= answer_start < clause.char_end:
            return clause.id
    return None

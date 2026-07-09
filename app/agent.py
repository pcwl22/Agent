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
from app.config import settings
from app.contract_taxonomy import infer_contract_type
from app.cuad_span_extractor import CUADSpanExtraction, build_span_extractor
from app.llm_reviewer import LLMReviewer
from app.logger import get_logger
from app.models import (
    Clause,
    Evidence,
    Finding,
    FindingType,
    ReviewReport,
    ReviewPerspective,
    ReviewStatus,
    RiskLevel,
    RiskSummary,
    SourceType,
    TraceStep,
)
from app.review_roles import (
    ReviewRoleProfile,
    get_review_role,
    normalize_review_perspective,
    role_risk_score,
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
        self.span_extractor = build_span_extractor()

    # ------------------------------------------------------------------ #
    # 对外主入口
    # ------------------------------------------------------------------ #
    def review(
        self,
        data: bytes,
        filename: str,
        *,
        use_span_extraction: bool = False,
        review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
    ) -> ReviewReport:
        """
        审查一份合同(从原始字节开始),返回完整报告。

        data     : 上传文件的原始字节
        filename : 原始文件名(用于判断类型与展示)
        """
        report_id = f"rpt-{uuid.uuid4().hex[:8]}"
        trace: list[TraceStep] = []
        role = get_review_role(review_perspective)
        perspective = role.perspective
        logger.info("开始审查合同: %s (report_id=%s)", filename, report_id)
        trace.append(TraceStep(
            step="review_role",
            detail=(
                f"审查角色: {role.label}; "
                f"我方别名: {('/'.join(role.self_aliases) if role.self_aliases else '无预设')}"
            ),
        ))

        # 1) 解析文本 --------------------------------------------------- #
        full_text = self._step(
            trace, "parse", lambda: parser.extract_text_from_bytes(data, filename),
            summary=lambda r: f"提取正文 {len(r)} 字",
        )
        if not full_text or not full_text.strip():
            trace.append(TraceStep(step="parse", detail="未能提取到有效文本,审查终止"))
            return ReviewReport(
                report_id=report_id, contract_name=filename,
                review_perspective=perspective,
                full_text="", clauses=[], findings=[],
                summary=RiskSummary(), trace=trace,
            )

        # 2) 条款切分 --------------------------------------------------- #
        clauses: list[Clause] = self._step(
            trace, "split", lambda: parser.split_clauses(full_text),
            summary=lambda r: f"切分出 {len(r)} 个条款",
        )

        # 3) 规则引擎(确定性护栏) ------------------------------------- #
        contract_type_code, contract_type_label = infer_contract_type(filename, full_text)
        trace.append(TraceStep(
            step="contract_type",
            detail=f"识别合同类型: {contract_type_label} ({contract_type_code})",
        ))

        rule_findings: list[Finding] = self._step(
            trace,
            "rule_engine",
            lambda: self.rule_engine.run(
                full_text,
                clauses,
                contract_type=contract_type_code,
                review_perspective=perspective,
            ),
            summary=lambda r: f"规则命中 {len(r)} 项",
            default=[],
        )

        # 4) LLM 审查(语义判断) --------------------------------------- #
        llm_findings, llm_meta = self._step(
            trace,
            "llm_review",
            lambda: self.llm_reviewer.review_clauses(clauses, review_perspective=perspective),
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
                lambda: self._run_span_extraction(full_text, clauses, role),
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
            lambda: self._merge_findings(rule_findings, span_findings, llm_findings, role),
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
            contract_type=contract_type_label,
            review_perspective=perspective,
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
        role: ReviewRoleProfile | None = None,
    ) -> tuple[list[Finding], dict]:
        """运行 CUAD 风格 Span 抽取,将可定位证据转换为待复核发现。"""
        role = role or get_review_role(ReviewPerspective.NEUTRAL)
        if not self.span_extractor.enabled:
            return [], {
                "enabled": False,
                "categories": 0,
                "spans": 0,
                "findings": 0,
            }

        findings: list[Finding] = []
        span_count = 0
        suppressed_low_confidence = 0
        no_answer_count = 0
        confidence_values: list[float] = []
        active_specs = [
            spec for spec in SPAN_EXTRACTION_CATEGORIES
            if spec["category"] in role.span_categories
        ]
        for spec in active_specs:
            extraction = self.span_extractor.extract(
                context=full_text,
                category=spec["category"],
                question=spec["question"],
            )
            if not extraction.has_answer:
                no_answer_count += 1
            span_count += len(extraction.spans)
            confidence_values.extend(span.confidence for span in extraction.spans)
            accepted_spans = [
                span
                for span in extraction.spans
                if span.confidence >= settings.span_extraction_min_confidence
            ]
            suppressed_low_confidence += len(extraction.spans) - len(accepted_spans)
            visible_extraction = extraction.model_copy(
                update={
                    "spans": accepted_spans,
                    "has_answer": bool(accepted_spans),
                }
            )
            findings.extend(
                _span_extraction_to_findings(
                    extraction=visible_extraction,
                    label=spec["label"],
                    clauses=clauses,
                    start_index=len(findings) + 1,
                    role=role,
                )
            )

        return findings, {
            "enabled": True,
            "categories": len(active_specs),
            "role": role.role_code,
            "spans": span_count,
            "findings": len(findings),
            "no_answer_categories": no_answer_count,
            "min_confidence": settings.span_extraction_min_confidence,
            "suppressed_low_confidence": suppressed_low_confidence,
            "average_confidence": (
                sum(confidence_values) / len(confidence_values)
                if confidence_values else 0.0
            ),
        }

    # ------------------------------------------------------------------ #
    # 去重合并
    # ------------------------------------------------------------------ #
    @staticmethod
    def _merge_findings(
        rule_findings: list[Finding],
        span_findings: list[Finding],
        llm_findings: list[Finding],
        role: ReviewRoleProfile | None = None,
    ) -> list[Finding]:
        """
        合并规则发现与 LLM 发现,并去重。

        去重策略:规则发现优先(确定性、有法规依据)。当 LLM 发现与某条规则发现
        指向"同一条款 + 同一类型"时,视为重复,丢弃 LLM 的那条,避免报告冗余。

        重新分配连续 id,保证报告内 id 唯一有序。
        """
        role = role or get_review_role(ReviewPerspective.NEUTRAL)
        merged: list[Finding] = []
        for finding in [*rule_findings, *span_findings, *llm_findings]:
            _attach_role_adjustments(finding, role)
            _attach_rewrite_suggestion(finding, role)
            target = _aggregation_target(finding, merged)
            if target is not None:
                target.metadata.setdefault("aggregated_findings", []).append(
                    _related_finding_payload(finding)
                )
                continue
            merged.append(finding)

        merged.sort(
            key=lambda x: (
                x.risk_level.weight,
                1 if x.evidence.source_type == SourceType.RULE else 0,
            ),
            reverse=True,
        )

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
    role: ReviewRoleProfile,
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
                metadata={
                    "span_category": extraction.category,
                    "review_role": role.role_code,
                    "role_label": role.label,
                    "answer_start": span.answer_start,
                    "answer_end": span.answer_end,
                    "confidence": span.confidence,
                    "has_answer": extraction.has_answer,
                    "rationale": span.rationale,
                },
                review_status=ReviewStatus.PENDING,
            )
        )
    return findings


def _attach_role_adjustments(finding: Finding, role: ReviewRoleProfile) -> None:
    score, topic, weight = role_risk_score(finding, role)
    finding.metadata.setdefault("review_role", role.role_code)
    finding.metadata.setdefault("role_label", role.label)
    finding.metadata["base_risk_weight"] = finding.risk_level.weight
    finding.metadata["role_risk_score"] = score
    finding.metadata["role_risk_weight"] = weight
    if topic:
        finding.metadata["role_risk_topic"] = topic


def _attach_rewrite_suggestion(finding: Finding, role: ReviewRoleProfile | None = None) -> None:
    if finding.metadata.get("rewrite_suggestion"):
        return
    role = role or get_review_role(ReviewPerspective.NEUTRAL)
    finding.metadata["rewrite_suggestion"] = _rewrite_template(finding, role)


def _rewrite_template(finding: Finding, role: ReviewRoleProfile | None = None) -> str:
    role = role or get_review_role(ReviewPerspective.NEUTRAL)
    rule_id = finding.evidence.rule_id or ""
    title = finding.title
    if rule_id == "R-PATTERN-UNILATERAL-CHANGE":
        if role.perspective == ReviewPerspective.PARTY_A:
            return "建议条款：乙方不得单方解除、变更或调整服务范围、交付标准、费用或期限；确需调整的，应提前书面说明理由并经甲方书面确认。"
        if role.perspective == ReviewPerspective.PARTY_B:
            return "建议条款：甲方不得单方解除、变更或调整需求、验收标准、付款节点或费用；确需调整的，应经双方协商一致，并相应顺延期限或补偿乙方合理成本。"
        return "建议条款：任何一方解除、变更或调整本合同项下权利义务，应提前书面通知对方，并经双方协商一致；法律规定或本合同明确约定的解除情形除外。"
    if rule_id == "R-PATTERN-IP-ASSIGNMENT":
        if role.perspective == ReviewPerspective.PARTY_A:
            return "建议条款：项目成果知识产权归属应与付款范围、交付清单和验收结果对应；甲方取得业务使用、维护、审计和必要再许可权利，乙方背景技术另行列明。"
        if role.perspective == ReviewPerspective.PARTY_B:
            return "建议条款：乙方保留背景知识产权、通用技术、工具组件和可复用经验；项目成果转让或授权范围以甲方已付款且附件明确列明的交付物为限。"
        return "建议条款：双方各自保留其背景知识产权。项目成果知识产权归属应按双方贡献和付款范围约定；乙方至少保留为履行、维护和复用通用技术所需的非排他使用权。"
    if rule_id == "R-PATTERN-EXCLUSIVE":
        return "建议条款：如需排他合作，应明确排他地域、业务范围、期限和最低采购/业绩条件；未满足条件时，受限方有权恢复与第三方合作。"
    if rule_id == "R-PRESENCE-INSURANCE":
        return "建议条款：乙方应根据服务风险维持商业责任保险或双方约定的其他保险，并在甲方合理要求时提供有效保单或保险凭证。"
    if rule_id == "R-PRESENCE-AUDIT":
        return "建议条款：甲方可在合理提前通知后，对与本合同履行、费用结算或合规义务相关的记录进行检查；双方应对审计中获悉的信息承担保密义务。"
    if "验收" in title:
        if role.perspective == ReviewPerspective.PARTY_A:
            return "建议条款：验收标准、资料清单、整改期限和复验方式应明确；甲方可在发现重大或隐蔽瑕疵后要求整改，并将通过验收作为付款前提。"
        if role.perspective == ReviewPerspective.PARTY_B:
            return "建议条款：甲方应在收到交付物后约定期限内一次性提出书面验收意见；逾期未反馈或已投入使用的，视为通过验收。"
        return "建议条款：验收标准、验收流程、整改期限和复验方式以附件《验收标准》为准；甲方应在收到交付物后约定期限内出具书面验收意见，逾期未反馈视为通过验收。"
    if "缺陷" in title:
        return "建议条款：重大缺陷是指导致核心功能不可用、系统无法正常运行、重大数据错误或安全事件的缺陷；一般缺陷不影响上线或付款节点，但乙方应在约定期限内修复。"
    if "管辖" in title or "争议" in title:
        return "建议条款：因本合同产生的争议，双方应先友好协商；协商不成的，提交被告所在地或合同履行地有管辖权的人民法院处理，或提交双方约定仲裁机构仲裁。"
    if finding.finding_type == FindingType.MISSING_CLAUSE:
        return f"建议条款：请补充“{finding.title.replace('缺少', '')}”相关条款，明确适用范围、触发条件、双方义务、违约后果和例外情形。"
    if role.perspective != ReviewPerspective.NEUTRAL:
        return f"{role.suggestion_prefix} 原建议：{finding.suggestion}"
    return f"建议条款：{finding.suggestion}"


def _aggregation_target(finding: Finding, merged: list[Finding]) -> Finding | None:
    if finding.evidence.source_type == SourceType.SPAN or finding.clause_id is None:
        return None
    for target in merged:
        if target.evidence.source_type == SourceType.SPAN:
            continue
        if target.clause_id != finding.clause_id:
            continue
        if target.finding_type == finding.finding_type or _same_topic(target, finding):
            return target
    return None


def _same_topic(a: Finding, b: Finding) -> bool:
    topics = ["知识产权", "验收", "缺陷", "解除", "终止", "管辖", "争议", "违约", "保密", "付款", "许可"]
    a_text = f"{a.title} {a.detail}"
    b_text = f"{b.title} {b.detail}"
    return any(topic in a_text and topic in b_text for topic in topics)


def _related_finding_payload(finding: Finding) -> dict:
    return {
        "title": finding.title,
        "risk_level": finding.risk_level.value,
        "source_type": finding.evidence.source_type.value,
        "detail": finding.detail,
        "suggestion": finding.suggestion,
        "quote": finding.evidence.quote,
        "rewrite_suggestion": finding.metadata.get("rewrite_suggestion", ""),
    }


def _clause_id_for_span(clauses: list[Clause], answer_start: int) -> str | None:
    if answer_start < 0:
        return None
    for clause in clauses:
        if clause.char_start <= answer_start < clause.char_end:
            return clause.id
    return None


def _normalize_review_perspective(value: ReviewPerspective | str) -> ReviewPerspective:
    return normalize_review_perspective(value)

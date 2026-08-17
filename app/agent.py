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
  - 每个租户 Agent 独占可变规则引擎,避免 runtime 快照跨租户污染
"""
from __future__ import annotations

import hashlib
import time
import uuid
from pathlib import Path

from app import parser
from app.config import settings
from app.contract_taxonomy import infer_contract_type
from app.llm_reviewer import LLMReviewer, PROMPT_VERSION
from app.logger import get_logger
from app.metrics import (
    contract_review_duration_seconds,
    contract_reviews_total,
    findings_per_review,
    rule_engine_duration_seconds,
    rule_executions_total,
)
from app.models import (
    Clause,
    Finding,
    FindingType,
    PipelineStatus,
    ReviewReport,
    ReviewPerspective,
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
from app.review_graph import ReviewState, build_review_graph

logger = get_logger(__name__)

_RULES_PATH = Path(__file__).resolve().parent.parent / "rules" / "general_commercial"


class ContractReviewAgent:
    """合同审查 Agent。一次实例化,可复用于多次审查。

    Agent 由依赖层按租户缓存,因此每个租户只需加载一次规则。规则引擎包含
    可变 runtime 快照和 revision,不能跨租户或跨 Agent 实例共享。
    """

    def __init__(
        self,
        rules_path: str | Path = _RULES_PATH,
        *,
        tenant_id: str = "default",
    ):
        self.tenant_id = tenant_id
        self.rule_engine = RuleEngine(rules_path)
        self.llm_reviewer = LLMReviewer(tenant_id=tenant_id)
        self.review_graph = build_review_graph(self)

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
        """Run the LangGraph review workflow and return its report."""
        state: ReviewState = {
            "data": data,
            "filename": filename,
            "use_span_extraction": use_span_extraction,
            "review_perspective": review_perspective,
        }
        result = self.review_graph.invoke(state)
        return result["report"]

    def _graph_prepare(self, state: ReviewState) -> ReviewState:
        """Initialize graph state for this tenant and review."""
        role = get_review_role(state.get("review_perspective", ReviewPerspective.NEUTRAL))
        snapshot = self.rule_engine.capture_execution_snapshot()
        trace = [TraceStep(
            step="review_role",
            detail=(
                f"审查角色: {role.label}; "
                f"我方别名: {('/'.join(role.self_aliases) if role.self_aliases else '无预设')}"
            ),
        )]
        filename = state["filename"]
        logger.info(
            "开始审查合同: filename_sha256=%s (report_id=%s)",
            hashlib.sha256(filename.encode("utf-8")).hexdigest()[:12],
            state.get("report_id"),
        )
        return {
            **state,
            "review_started": time.perf_counter(),
            "trace": trace,
            "report_id": f"rpt-{uuid.uuid4().hex}",
            "rule_snapshot": snapshot,
            "artifact_identity": dict(snapshot.artifact_identity or {}),
            "role": role,
            "perspective": role.perspective,
        }

    def _graph_parse(self, state: ReviewState) -> ReviewState:
        trace = state["trace"]
        full_text = self._step(
            trace, "parse",
            lambda: parser.extract_text_from_bytes(state["data"], state["filename"]),
            summary=lambda value: f"提取正文 {len(value)} 字",
        )
        if full_text and full_text.strip():
            return {**state, "full_text": full_text}
        trace[-1].status = "failed"
        trace[-1].error_code = "PARSE_EMPTY"
        trace[-1].detail = "未能提取到有效文本,审查终止"
        return {**state, "full_text": "", "terminal": True}

    def _graph_split(self, state: ReviewState) -> ReviewState:
        clauses = self._step(
            state["trace"], "split", lambda: parser.split_clauses(state["full_text"]),
            summary=lambda value: f"切分出 {len(value)} 个条款",
        )
        return {**state, "clauses": clauses}

    def _graph_classify(self, state: ReviewState) -> ReviewState:
        code, label = infer_contract_type(state["filename"], state["full_text"])
        state["trace"].append(TraceStep(
            step="contract_type", detail=f"识别合同类型: {label} ({code})"
        ))
        return {**state, "contract_type_code": code, "contract_type_label": label}

    def _graph_rules(self, state: ReviewState) -> ReviewState:
        started = time.perf_counter()
        findings = self._step(
            state["trace"], "rule_engine",
            lambda: self.rule_engine.run_snapshot(
                state["rule_snapshot"], state["full_text"], state["clauses"],
                contract_type=state["contract_type_code"],
                review_perspective=state["perspective"],
            ),
            summary=lambda value: f"规则命中 {len(value)} 项",
            default=[], error_code="RULE_ENGINE_FAILED",
        )
        rule_engine_duration_seconds.labels(tenant_id=self.tenant_id).observe(
            time.perf_counter() - started
        )
        rule_trace = next((item for item in reversed(state["trace"]) if item.step == "rule_engine"), None)
        if rule_trace is not None and rule_trace.status == "success":
            matched = {item.evidence.rule_id for item in findings if item.evidence.rule_id}
            for rule in getattr(state["rule_snapshot"], "rules", ()):
                rule_id = str(rule.get("id") or "unknown")
                rule_executions_total.labels(
                    tenant_id=self.tenant_id, rule_id=rule_id,
                    matched=str(rule_id in matched).lower(),
                ).inc()
        return {**state, "rule_findings": findings}

    def _graph_llm(self, state: ReviewState) -> ReviewState:
        llm_findings, meta = self._step(
            state["trace"], "llm_review",
            lambda: self.llm_reviewer.review_clauses(
                state["clauses"], review_perspective=state["perspective"]
            ),
            summary=lambda value: (
                f"LLM 发现 {len(value[0])} 项 (审查 {value[1].get('reviewed', 0)} 条款, "
                f"重试 {value[1].get('retries', 0)} 次, 降级 {value[1].get('degraded', False)})"
            ),
            default=([], {"degraded": True}), error_code="LLM_REVIEW_FAILED",
        )
        if meta.get("degraded"):
            _mark_trace_degraded(state["trace"], "llm_review", "LLM_PARTIAL_FAILURE")
        if int(meta.get("invalid_evidence_quotes", 0) or 0) > 0:
            _mark_trace_degraded(state["trace"], "llm_evidence", "LLM_EVIDENCE_INVALID")
        span_findings = []
        if state.get("use_span_extraction"):
            state["trace"].append(TraceStep(step="span_extraction", detail="外部证据抽取已停用,跳过该步骤"))
        return {**state, "llm_findings": llm_findings, "llm_meta": meta, "span_findings": span_findings}

    def _graph_merge(self, state: ReviewState) -> ReviewState:
        role = state["role"]
        merged = self._step(
            state["trace"], "merge",
            lambda: self._merge_findings(
                state.get("rule_findings", []), state.get("span_findings", []),
                state.get("llm_findings", []), role,
            ),
            summary=lambda value: f"合并去重后共 {len(value)} 项发现",
            default=lambda: self._fallback_merge_findings(
                state.get("rule_findings", []), state.get("span_findings", []),
                state.get("llm_findings", []), role,
            ), error_code="MERGE_FAILED",
        )
        return {**state, "merged": merged}

    def _graph_summarize(self, state: ReviewState) -> ReviewState:
        summary = RiskSummary.from_findings(state.get("merged", []))
        state["trace"].append(TraceStep(
            step="summarize",
            detail=f"高危 {summary.high} / 中危 {summary.medium} / 低危 {summary.low} / 提示 {summary.info}",
        ))
        return {**state, "summary": summary}

    def _graph_report(self, state: ReviewState) -> ReviewState:
        trace = state["trace"]
        degraded_steps = list(dict.fromkeys(item.step for item in trace if item.status in {"degraded", "failed"}))
        error_codes = list(dict.fromkeys(item.error_code for item in trace if item.error_code))
        summary = state.get("summary", RiskSummary())
        meta = state.get("llm_meta", {})
        report = ReviewReport(
            report_id=state["report_id"], schema_version="1.3", contract_name=state["filename"],
            contract_type=state.get("contract_type_label", "通用商务合同"),
            review_perspective=state["perspective"],
            source_sha256=hashlib.sha256(state["data"]).hexdigest(),
            current_text_sha256=hashlib.sha256(state.get("full_text", "").encode("utf-8")).hexdigest(),
            rule_version=state["rule_snapshot"].version,
            rule_revision=state["rule_snapshot"].revision,
            rule_artifact_sha256=str(state["artifact_identity"].get("manifest_sha256") or ""),
            rule_artifact_status=str(state["artifact_identity"].get("status") or "legacy"),
            rule_artifact_key_id=str(state["artifact_identity"].get("key_id") or ""),
            llm_provider=str(meta.get("provider") or "deepseek"),
            llm_model=str(meta.get("model") or settings.deepseek_model),
            prompt_version=PROMPT_VERSION, llm_stats=meta,
            pipeline_status=PipelineStatus.FAILED if state.get("terminal") else (
                PipelineStatus.DEGRADED if degraded_steps else PipelineStatus.COMPLETE
            ),
            degraded_steps=degraded_steps, error_codes=error_codes,
            rule_engine_executed=any(item.step == "rule_engine" and item.status == "success" for item in trace),
            full_text=state.get("full_text", ""), clauses=state.get("clauses", []),
            findings=state.get("merged", []), summary=summary, trace=trace,
        )
        self._observe_review(report, state["review_started"])
        logger.info("审查完成: %s 共 %d 项发现 (高危 %d)", report.report_id, summary.total, summary.high)
        return {**state, "report": report}

    def _run_pipeline(
        self,
        data: bytes,
        filename: str,
        *,
        use_span_extraction: bool = False,
        review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
    ) -> ReviewReport:
        """Compatibility implementation used while nodes are extracted incrementally."""
        review_started = time.perf_counter()
        report_id = f"rpt-{uuid.uuid4().hex}"
        trace: list[TraceStep] = []
        rule_snapshot = self.rule_engine.capture_execution_snapshot()
        artifact_identity = dict(rule_snapshot.artifact_identity or {})
        role = get_review_role(review_perspective)
        perspective = role.perspective
        filename_digest = hashlib.sha256(filename.encode("utf-8")).hexdigest()[:12]
        logger.info(
            "开始审查合同: filename_sha256=%s (report_id=%s)",
            filename_digest,
            report_id,
        )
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
            trace[-1].status = "failed"
            trace[-1].error_code = "PARSE_EMPTY"
            trace[-1].detail = "未能提取到有效文本,审查终止"
            report = ReviewReport(
                report_id=report_id, schema_version="1.3", contract_name=filename,
                review_perspective=perspective,
                source_sha256=hashlib.sha256(data).hexdigest(),
                current_text_sha256=hashlib.sha256(b"").hexdigest(),
                rule_version=rule_snapshot.version,
                rule_revision=rule_snapshot.revision,
                rule_artifact_sha256=str(artifact_identity.get("manifest_sha256") or ""),
                rule_artifact_status=str(artifact_identity.get("status") or "legacy"),
                rule_artifact_key_id=str(artifact_identity.get("key_id") or ""),
                llm_model=settings.deepseek_model,
                prompt_version=PROMPT_VERSION,
                pipeline_status=PipelineStatus.FAILED,
                degraded_steps=["parse"],
                error_codes=["PARSE_EMPTY"],
                rule_engine_executed=False,
                full_text="", clauses=[], findings=[],
                summary=RiskSummary(), trace=trace,
            )
            self._observe_review(report, review_started)
            return report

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

        rule_started = time.perf_counter()
        rule_findings: list[Finding] = self._step(
            trace,
            "rule_engine",
            lambda: self.rule_engine.run_snapshot(
                rule_snapshot,
                full_text,
                clauses,
                contract_type=contract_type_code,
                review_perspective=perspective,
            ),
            summary=lambda r: f"规则命中 {len(r)} 项",
            default=[],
            error_code="RULE_ENGINE_FAILED",
        )
        rule_duration = time.perf_counter() - rule_started
        rule_engine_duration_seconds.labels(tenant_id=self.tenant_id).observe(rule_duration)
        rule_trace = next((item for item in trace if item.step == "rule_engine"), None)
        if rule_trace is not None and rule_trace.status == "success":
            matched_rule_ids = {
                finding.evidence.rule_id
                for finding in rule_findings
                if finding.evidence.rule_id
            }
            for rule in getattr(rule_snapshot, "rules", ()):
                rule_id = str(rule.get("id") or "unknown")
                rule_executions_total.labels(
                    tenant_id=self.tenant_id,
                    rule_id=rule_id,
                    matched=str(rule_id in matched_rule_ids).lower(),
                ).inc()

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
            error_code="LLM_REVIEW_FAILED",
        )
        if llm_meta.get("degraded"):
            _mark_trace_degraded(trace, "llm_review", "LLM_PARTIAL_FAILURE")
        if int(llm_meta.get("invalid_evidence_quotes", 0) or 0) > 0:
            _mark_trace_degraded(trace, "llm_evidence", "LLM_EVIDENCE_INVALID")

        # 5) 外部证据抽取已停用 ---------------------------------------- #
        span_findings: list[Finding] = []
        if use_span_extraction:
            trace.append(TraceStep(step="span_extraction", detail="外部证据抽取已停用,跳过该步骤"))

        # 6) 去重合并 --------------------------------------------------- #
        merged = self._step(
            trace, "merge",
            lambda: self._merge_findings(rule_findings, span_findings, llm_findings, role),
            summary=lambda r: f"合并去重后共 {len(r)} 项发现",
            default=lambda: self._fallback_merge_findings(
                rule_findings,
                span_findings,
                llm_findings,
                role,
            ),
            error_code="MERGE_FAILED",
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

        degraded_steps = list(
            dict.fromkeys(item.step for item in trace if item.status in {"degraded", "failed"})
        )
        error_codes = list(
            dict.fromkeys(item.error_code for item in trace if item.error_code)
        )
        report = ReviewReport(
            report_id=report_id,
            schema_version="1.3",
            contract_name=filename,
            contract_type=contract_type_label,
            review_perspective=perspective,
            source_sha256=hashlib.sha256(data).hexdigest(),
            current_text_sha256=hashlib.sha256(full_text.encode("utf-8")).hexdigest(),
            rule_version=rule_snapshot.version,
            rule_revision=rule_snapshot.revision,
            rule_artifact_sha256=str(artifact_identity.get("manifest_sha256") or ""),
            rule_artifact_status=str(artifact_identity.get("status") or "legacy"),
            rule_artifact_key_id=str(artifact_identity.get("key_id") or ""),
            llm_provider=str(llm_meta.get("provider") or "deepseek"),
            llm_model=str(llm_meta.get("model") or settings.deepseek_model),
            prompt_version=PROMPT_VERSION,
            llm_stats=llm_meta,
            pipeline_status=(
                PipelineStatus.DEGRADED if degraded_steps else PipelineStatus.COMPLETE
            ),
            degraded_steps=degraded_steps,
            error_codes=error_codes,
            rule_engine_executed=bool(rule_trace and rule_trace.status == "success"),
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
        self._observe_review(report, review_started)
        return report

    def _observe_review(self, report: ReviewReport, started_at: float) -> None:
        perspective = report.review_perspective.value
        status = report.pipeline_status.value
        contract_reviews_total.labels(
            tenant_id=self.tenant_id,
            perspective=perspective,
            status=status,
        ).inc()
        contract_review_duration_seconds.labels(
            tenant_id=self.tenant_id,
            perspective=perspective,
        ).observe(time.perf_counter() - started_at)
        for risk_level in ("high", "medium", "low", "info"):
            findings_per_review.labels(
                tenant_id=self.tenant_id,
                risk_level=risk_level,
            ).observe(getattr(report.summary, risk_level))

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
                if finding.risk_level.weight > target.risk_level.weight:
                    target.metadata.setdefault(
                        "aggregation_original_risk_level",
                        target.risk_level.value,
                    )
                    target.risk_level = finding.risk_level
                    _attach_role_adjustments(target, role)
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

    @staticmethod
    def _fallback_merge_findings(
        rule_findings: list[Finding],
        span_findings: list[Finding],
        llm_findings: list[Finding],
        role: ReviewRoleProfile,
    ) -> list[Finding]:
        """Preserve every finding with safe metadata/IDs when aggregation fails."""
        findings = [*rule_findings, *span_findings, *llm_findings]
        for finding in findings:
            _attach_role_adjustments(finding, role)
            _attach_rewrite_suggestion(finding, role)
        findings.sort(key=lambda item: item.risk_level.weight, reverse=True)
        for index, finding in enumerate(findings, start=1):
            finding.id = f"f-{index:03d}"
        return findings

    # ------------------------------------------------------------------ #
    # 单步执行封装:计时 + trace + 异常隔离
    # ------------------------------------------------------------------ #
    def _step(self, trace, name, fn, summary, default=None, error_code=None):
        """
        执行一个流水线步骤:记录耗时、写 trace、隔离异常。

        任一步失败时返回 default(若提供)并记入 trace,不让整条流水线崩溃。
        default 为 None 且失败时,异常向上抛出(用于不可恢复的关键步骤,如解析)。
        """
        t0 = time.perf_counter()
        try:
            result = fn()
            dur = (time.perf_counter() - t0) * 1000
            trace.append(TraceStep(
                step=name,
                detail=summary(result),
                status="success",
                duration_ms=round(dur, 1),
            ))
            return result
        except Exception:  # noqa: BLE001
            dur = (time.perf_counter() - t0) * 1000
            logger.exception("步骤 %s 失败", name)
            trace.append(TraceStep(
                step=name,
                detail="步骤执行失败，详细信息已记录到服务端日志",
                status="degraded" if default is not None else "failed",
                error_code=error_code,
                duration_ms=round(dur, 1),
            ))
            if default is not None:
                return default() if callable(default) else default
            raise


def _mark_trace_degraded(
    trace: list[TraceStep],
    step: str,
    error_code: str,
) -> None:
    item = next((entry for entry in reversed(trace) if entry.step == step), None)
    if item is None:
        trace.append(
            TraceStep(
                step=step,
                detail="步骤发生降级，详细信息见统计字段",
                status="degraded",
                error_code=error_code,
            )
        )
        return
    item.status = "degraded"
    item.error_code = item.error_code or error_code


def _attach_role_adjustments(finding: Finding, role: ReviewRoleProfile) -> None:
    score, topic, weight = role_risk_score(finding, role)
    finding.metadata.setdefault("review_role", role.role_code)
    finding.metadata.setdefault("role_label", role.label)
    finding.metadata.setdefault("base_risk_weight", finding.risk_level.weight)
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
        if target.evidence.source_type == finding.evidence.source_type:
            continue
        if target.clause_id != finding.clause_id:
            continue
        if _same_topic(target, finding):
            return target
    return None


def _same_topic(a: Finding, b: Finding) -> bool:
    topics = ("知识产权", "验收", "缺陷", "解除", "终止", "管辖", "争议", "违约", "保密", "付款", "许可")

    def title_topics(finding: Finding) -> set[str]:
        return {topic for topic in topics if topic in finding.title}

    # Detail text often explains several related risks at once.  Only the
    # independently authored titles are stable enough to decide aggregation.
    a_topics = title_topics(a)
    b_topics = title_topics(b)
    return bool(a_topics) and a_topics == b_topics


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


def _normalize_review_perspective(value: ReviewPerspective | str) -> ReviewPerspective:
    return normalize_review_perspective(value)

"""Risk stage implementation."""

from __future__ import annotations

from app.graph.state import ContractState
from app.review.context import ReviewContext
import time
from app.models import Finding, RiskSummary, TraceStep
from app.metrics import rule_engine_duration_seconds, rule_executions_total
from app.review.execution import mark_trace_degraded as _mark_trace_degraded


def rules(context: ReviewContext, state: ContractState) -> ContractState:
    started = time.perf_counter()
    findings = context._step(
        state["trace"],
        "rule_engine",
        lambda: context.rule_engine.run_snapshot(
            state["rule_snapshot"],
            state["full_text"],
            state["clauses"],
            contract_type=state["contract_type_code"],
            review_perspective=state["perspective"],
        ),
        summary=lambda value: f"规则命中 {len(value)} 项",
        default=[],
        error_code="RULE_ENGINE_FAILED",
    )
    rule_engine_duration_seconds.labels(tenant_id=context.tenant_id).observe(
        time.perf_counter() - started
    )
    rule_trace = next(
        (item for item in reversed(state["trace"]) if item.step == "rule_engine"), None
    )
    if rule_trace is not None and rule_trace.status == "success":
        matched = {item.evidence.rule_id for item in findings if item.evidence.rule_id}
        for rule in getattr(state["rule_snapshot"], "rules", ()):
            rule_id = str(rule.get("id") or "unknown")
            rule_executions_total.labels(
                tenant_id=context.tenant_id,
                rule_id=rule_id,
                matched=str(rule_id in matched).lower(),
            ).inc()
    return {**state, "rule_findings": findings}


def llm(context: ReviewContext, state: ContractState) -> ContractState:
    llm_findings, meta = context._step(
        state["trace"],
        "llm_review",
        lambda: context.llm_reviewer.review_clauses(
            state["clauses"], review_perspective=state["perspective"]
        ),
        summary=lambda value: (
            f"LLM 发现 {len(value[0])} 项 (审查 {value[1].get('reviewed', 0)} 条款, "
            f"重试 {value[1].get('retries', 0)} 次, 降级 {value[1].get('degraded', False)})"
        ),
        default=([], {"degraded": True}),
        error_code="LLM_REVIEW_FAILED",
    )
    if meta.get("degraded"):
        _mark_trace_degraded(state["trace"], "llm_review", "LLM_PARTIAL_FAILURE")
    if int(meta.get("invalid_evidence_quotes", 0) or 0) > 0:
        _mark_trace_degraded(state["trace"], "llm_evidence", "LLM_EVIDENCE_INVALID")
    span_findings: list[Finding] = []
    if state.get("use_span_extraction"):
        state["trace"].append(
            TraceStep(step="span_extraction", detail="外部证据抽取已停用,跳过该步骤")
        )
    return {
        **state,
        "llm_findings": llm_findings,
        "llm_meta": meta,
        "span_findings": span_findings,
    }


def merge(context: ReviewContext, state: ContractState) -> ContractState:
    role = state["role"]
    merged = context._step(
        state["trace"],
        "merge",
        lambda: context._merge_findings(
            state.get("rule_findings", []),
            state.get("span_findings", []),
            state.get("llm_findings", []),
            role,
        ),
        summary=lambda value: f"合并去重后共 {len(value)} 项发现",
        default=lambda: context._fallback_merge_findings(
            state.get("rule_findings", []),
            state.get("span_findings", []),
            state.get("llm_findings", []),
            role,
        ),
        error_code="MERGE_FAILED",
    )
    return {**state, "merged": merged}


def summarize(context: ReviewContext, state: ContractState) -> ContractState:
    summary = RiskSummary.from_findings(state.get("merged", []))
    state["trace"].append(
        TraceStep(
            step="summarize",
            detail=f"高危 {summary.high} / 中危 {summary.medium} / 低危 {summary.low} / 提示 {summary.info}",
        )
    )
    return {**state, "summary": summary}

"""Report stage implementation."""

from __future__ import annotations

from app.graph.state import ContractState
from app.review.context import ReviewContext
import hashlib
import time
from pathlib import Path
from app.config import settings
from app.logger import get_logger
from app.llm_reviewer import PROMPT_VERSION
from app.models import PipelineStatus, ReviewReport, RiskSummary
from app.metrics import (
    contract_review_duration_seconds,
    contract_reviews_total,
    findings_per_review,
)

logger = get_logger(__name__)


def report(context: ReviewContext, state: ContractState) -> ContractState:
    trace = state["trace"]
    degraded_steps = list(
        dict.fromkeys(
            item.step for item in trace if item.status in {"degraded", "failed"}
        )
    )
    error_codes = list(
        dict.fromkeys(item.error_code for item in trace if item.error_code)
    )
    summary = state.get("summary", RiskSummary())
    meta = state.get("llm_meta", {})
    report = ReviewReport(
        report_id=state["report_id"],
        schema_version="1.4",
        contract_name=state["filename"],
        contract_type=state.get("contract_type_label", "通用商务合同"),
        review_perspective=state["perspective"],
        source_sha256=hashlib.sha256(Path(state["file_path"]).read_bytes()).hexdigest(),
        current_text_sha256=hashlib.sha256(
            state.get("full_text", "").encode("utf-8")
        ).hexdigest(),
        rule_version=state["rule_snapshot"].version,
        rule_revision=state["rule_snapshot"].revision,
        rule_artifact_sha256=str(
            state["artifact_identity"].get("manifest_sha256") or ""
        ),
        rule_artifact_status=str(state["artifact_identity"].get("status") or "legacy"),
        rule_artifact_key_id=str(state["artifact_identity"].get("key_id") or ""),
        llm_provider=str(meta.get("provider") or "deepseek"),
        llm_model=str(meta.get("model") or settings.deepseek_model),
        prompt_version=PROMPT_VERSION,
        llm_stats=meta,
        pipeline_status=PipelineStatus.FAILED
        if state.get("terminal")
        else (PipelineStatus.DEGRADED if degraded_steps else PipelineStatus.COMPLETE),
        degraded_steps=degraded_steps,
        error_codes=error_codes,
        rule_engine_executed=any(
            item.step == "rule_engine" and item.status == "success" for item in trace
        ),
        full_text=state.get("full_text", ""),
        clauses=state.get("clauses", []),
        findings=state.get("merged", []),
        summary=summary,
        trace=trace,
    )
    context._observe_review(report, state["review_started"])
    logger.info(
        "审查完成: %s 共 %d 项发现 (高危 %d)",
        report.report_id,
        summary.total,
        summary.high,
    )
    return {**state, "report": report}


def observe_review(
    context: ReviewContext, report: ReviewReport, started_at: float
) -> None:
    perspective = report.review_perspective.value
    status = report.pipeline_status.value
    contract_reviews_total.labels(
        tenant_id=context.tenant_id,
        perspective=perspective,
        status=status,
    ).inc()
    contract_review_duration_seconds.labels(
        tenant_id=context.tenant_id,
        perspective=perspective,
    ).observe(time.perf_counter() - started_at)
    for risk_level in ("high", "medium", "low", "info"):
        findings_per_review.labels(
            tenant_id=context.tenant_id,
            risk_level=risk_level,
        ).observe(getattr(report.summary, risk_level))

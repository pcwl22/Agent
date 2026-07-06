"""Evaluation and feedback routes."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app import evaluation
from app.api_helpers import audit, list_stored_reports
from app.auth import require_api_key
from app.dependencies import get_agent, get_store
from app.schemas import (
    EvaluationSummary,
    FeedbackSummary,
    RealSampleCreate,
    RealSampleItem,
    RuleImprovementItem,
)

router = APIRouter(dependencies=[Depends(require_api_key)])


@router.get("/evaluation/summary", response_model=EvaluationSummary)
def evaluation_summary(agent: Any = Depends(get_agent)) -> EvaluationSummary:
    """返回样本评估和 CUAD 数据可用性摘要。"""
    summary = evaluation.build_evaluation_summary(agent=agent)
    evaluation.record_evaluation_run(summary)
    return summary


@router.post("/evaluation/real-samples", response_model=RealSampleItem)
def create_real_sample(
    body: RealSampleCreate,
    store: Any = Depends(get_store),
) -> RealSampleItem:
    """登记一条真实合同脱敏评估样本。"""
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="样本文本为空")
    sample = RealSampleItem(
        sample_id=f"real-{uuid.uuid4().hex[:10]}",
        name=body.name.strip() or "未命名真实样本",
        source_label=body.source_label.strip() or "manual",
        redacted_text=evaluation.redact_text(body.text),
        expected_rule_ids=body.expected_rule_ids,
        must_not_hit=body.must_not_hit,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    samples = evaluation.load_real_samples()
    samples.append(sample.model_dump())
    path = evaluation.real_samples_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(samples, ensure_ascii=False, indent=2), encoding="utf-8")
    audit(
        "evaluation.real_sample.create",
        "real_sample",
        sample.sample_id,
        {"name": sample.name, "source_label": sample.source_label},
        store=store,
    )
    return sample


@router.get("/evaluation/real-samples", response_model=list[RealSampleItem])
def list_real_samples() -> list[RealSampleItem]:
    """列出已登记的真实合同脱敏样本。"""
    return [RealSampleItem.model_validate(item) for item in evaluation.load_real_samples()]


@router.get("/evaluation/real-samples/summary", response_model=EvaluationSummary)
def real_samples_summary(agent: Any = Depends(get_agent)) -> EvaluationSummary:
    """对真实合同脱敏样本运行规则评估。"""
    samples = evaluation.load_real_samples()
    return evaluation.build_summary_from_cases(
        samples,
        include_cuad=False,
        trend=[],
        agent=agent,
    )


@router.get("/feedback/summary", response_model=FeedbackSummary)
def feedback_summary(store: Any = Depends(get_store)) -> FeedbackSummary:
    """汇总人工复核反馈,用于规则/Span 持续改进。"""
    reports = list_stored_reports(store=store)
    findings = [finding for report in reports for finding in report.findings]
    status_counts = {
        "pending": 0,
        "confirmed": 0,
        "dismissed": 0,
        "resolved": 0,
    }
    for finding in findings:
        status_counts[finding.review_status.value] = status_counts.get(finding.review_status.value, 0) + 1

    span_findings = [f for f in findings if f.evidence.source_type.value == "span"]
    rule_findings = [f for f in findings if f.evidence.source_type.value == "rule"]
    span_conf = [
        float(f.metadata.get("confidence", 0.0))
        for f in span_findings
        if isinstance(f.metadata.get("confidence"), (int, float))
    ]
    return FeedbackSummary(
        reports=len(reports),
        findings=len(findings),
        pending=status_counts.get("pending", 0),
        confirmed=status_counts.get("confirmed", 0),
        dismissed=status_counts.get("dismissed", 0),
        resolved=status_counts.get("resolved", 0),
        span_findings=len(span_findings),
        span_confirmed=sum(1 for f in span_findings if f.review_status.value == "confirmed"),
        span_dismissed=sum(1 for f in span_findings if f.review_status.value == "dismissed"),
        span_average_confidence=(sum(span_conf) / len(span_conf) if span_conf else 0.0),
        rule_confirmed=sum(1 for f in rule_findings if f.review_status.value == "confirmed"),
        rule_dismissed=sum(1 for f in rule_findings if f.review_status.value == "dismissed"),
    )


@router.get("/feedback/rule-improvements", response_model=list[RuleImprovementItem])
def rule_improvements(store: Any = Depends(get_store)) -> list[RuleImprovementItem]:
    """按人工复核状态汇总规则优化候选。"""
    buckets: dict[str, dict[str, Any]] = {}
    for report in list_stored_reports(store=store):
        for finding in report.findings:
            rule_id = finding.evidence.rule_id
            if not rule_id or finding.evidence.source_type.value == "span":
                continue
            bucket = buckets.setdefault(
                rule_id,
                {
                    "rule_id": rule_id,
                    "title": finding.title,
                    "confirmed": 0,
                    "dismissed": 0,
                    "resolved": 0,
                    "pending": 0,
                },
            )
            bucket[finding.review_status.value] = bucket.get(finding.review_status.value, 0) + 1

    items = []
    for bucket in buckets.values():
        dismissed = int(bucket.get("dismissed", 0))
        confirmed = int(bucket.get("confirmed", 0))
        resolved = int(bucket.get("resolved", 0))
        pending = int(bucket.get("pending", 0))
        if dismissed > confirmed + resolved:
            recommendation = "忽略较多，建议收窄触发条件或降低风险等级"
        elif confirmed + resolved >= 2:
            recommendation = "有效命中较多，建议沉淀为高优先级规则样本"
        else:
            recommendation = "继续积累复核样本"
        items.append(
            RuleImprovementItem(
                rule_id=str(bucket["rule_id"]),
                title=str(bucket["title"]),
                confirmed=confirmed,
                dismissed=dismissed,
                resolved=resolved,
                pending=pending,
                recommendation=recommendation,
            )
        )
    return sorted(items, key=lambda item: (item.dismissed, item.confirmed + item.resolved), reverse=True)[:20]

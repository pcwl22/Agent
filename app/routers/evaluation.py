"""Evaluation and feedback routes."""
from __future__ import annotations

import json
import re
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
    FeedbackConvertRequest,
    FeedbackSummary,
    RealSampleCreate,
    RealSampleItem,
    RealSampleUpdate,
    RuleCandidateDecisionResult,
    RuleCandidateItem,
    RuleListItem,
    RuleImprovementItem,
)

router = APIRouter(dependencies=[Depends(require_api_key)])


def _save_real_samples(samples: list[dict]) -> None:
    path = evaluation.real_samples_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(samples, ensure_ascii=False, indent=2), encoding="utf-8")


def _save_rule_candidates(candidates: list[dict]) -> None:
    path = evaluation.rule_candidates_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(candidates, ensure_ascii=False, indent=2), encoding="utf-8")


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
    _save_real_samples(samples)
    audit(
        "evaluation.real_sample.create",
        "real_sample",
        sample.sample_id,
        {"name": sample.name, "source_label": sample.source_label},
        store=store,
    )
    return sample


@router.patch("/evaluation/real-samples/{sample_id}", response_model=RealSampleItem)
def update_real_sample(
    sample_id: str,
    body: RealSampleUpdate,
    store: Any = Depends(get_store),
) -> RealSampleItem:
    """编辑一条真实合同脱敏评估样本。"""
    samples = evaluation.load_real_samples()
    for index, sample in enumerate(samples):
        if str(sample.get("sample_id")) != sample_id:
            continue
        item = RealSampleItem.model_validate(sample)
        if body.name is not None:
            item.name = body.name.strip() or "未命名真实样本"
        if body.source_label is not None:
            item.source_label = body.source_label.strip() or "manual"
        if body.text is not None:
            if not body.text.strip():
                raise HTTPException(status_code=400, detail="样本文本为空")
            item.redacted_text = evaluation.redact_text(body.text)
        if body.expected_rule_ids is not None:
            item.expected_rule_ids = body.expected_rule_ids
        if body.must_not_hit is not None:
            item.must_not_hit = body.must_not_hit
        samples[index] = item.model_dump()
        _save_real_samples(samples)
        audit(
            "evaluation.real_sample.update",
            "real_sample",
            sample_id,
            {"name": item.name, "source_label": item.source_label},
            store=store,
        )
        return item
    raise HTTPException(status_code=404, detail="真实样本不存在")


@router.delete("/evaluation/real-samples/{sample_id}")
def delete_real_sample(
    sample_id: str,
    store: Any = Depends(get_store),
) -> dict[str, str]:
    """删除一条真实合同脱敏评估样本。"""
    samples = evaluation.load_real_samples()
    kept = [sample for sample in samples if str(sample.get("sample_id")) != sample_id]
    if len(kept) == len(samples):
        raise HTTPException(status_code=404, detail="真实样本不存在")
    _save_real_samples(kept)
    audit(
        "evaluation.real_sample.delete",
        "real_sample",
        sample_id,
        {"sample_id": sample_id},
        store=store,
    )
    return {"status": "deleted"}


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


def _rate(part: int, total: int) -> float:
    return round(part / total, 2) if total else 0.0


def _rule_feedback_decision(
    *,
    total: int,
    confirmed: int,
    dismissed: int,
    resolved: int,
    pending: int,
) -> tuple[str, str, str]:
    useful = confirmed + resolved
    confirmed_rate = _rate(useful, total)
    dismissed_rate = _rate(dismissed, total)
    if dismissed >= 2 and dismissed_rate >= 0.5:
        priority = "high" if total >= 3 else "medium"
        return priority, "narrow", "忽略占比较高，建议收窄触发条件、补充排除词或降低风险等级"
    if useful >= 2 and confirmed_rate >= 0.6:
        priority = "high" if useful >= 3 else "medium"
        return priority, "promote", "有效命中稳定，建议沉淀为高优先级样本并保留当前规则"
    if pending >= 2 and pending >= useful + dismissed:
        return "medium", "review", "待复核较多，建议先集中复核后再决定调参方向"
    return "low", "observe", "样本量仍少，建议继续积累人工复核记录"


@router.get("/feedback/rule-improvements", response_model=list[RuleImprovementItem])
def rule_improvements(store: Any = Depends(get_store)) -> list[RuleImprovementItem]:
    """按人工复核状态生成可排序的规则优化队列。"""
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
        total = confirmed + dismissed + resolved + pending
        priority, action, recommendation = _rule_feedback_decision(
            total=total,
            confirmed=confirmed,
            dismissed=dismissed,
            resolved=resolved,
            pending=pending,
        )
        items.append(
            RuleImprovementItem(
                rule_id=str(bucket["rule_id"]),
                title=str(bucket["title"]),
                total=total,
                confirmed=confirmed,
                dismissed=dismissed,
                resolved=resolved,
                pending=pending,
                confirmed_rate=_rate(confirmed + resolved, total),
                dismissed_rate=_rate(dismissed, total),
                priority=priority,
                action=action,
                recommendation=recommendation,
            )
        )
    priority_weight = {"high": 3, "medium": 2, "low": 1}
    action_weight = {"narrow": 4, "promote": 3, "review": 2, "observe": 1}
    return sorted(
        items,
        key=lambda item: (
            priority_weight[item.priority],
            action_weight[item.action],
            item.dismissed_rate,
            item.confirmed_rate,
            item.total,
        ),
        reverse=True,
    )[:20]


@router.post(
    "/feedback/rule-improvements/{rule_id}/real-sample",
    response_model=RealSampleItem,
)
def convert_rule_feedback_to_real_sample(
    rule_id: str,
    body: FeedbackConvertRequest | None = None,
    store: Any = Depends(get_store),
) -> RealSampleItem:
    """把某条规则的人工反馈一键沉淀为真实样本。"""
    item = _rule_improvement_item(rule_id, store)
    action = body.action if body and body.action else item.action
    examples = _feedback_examples_for_rule(rule_id, action, store)
    if not examples:
        raise HTTPException(status_code=400, detail="没有可沉淀的人工反馈片段")
    sample = RealSampleItem(
        sample_id=f"real-{uuid.uuid4().hex[:10]}",
        name=f"反馈沉淀-{item.title}",
        source_label=f"feedback:{action}",
        redacted_text=evaluation.redact_text("\n\n".join(examples)),
        expected_rule_ids=[rule_id] if action != "narrow" else [],
        must_not_hit=[rule_id] if action == "narrow" else [],
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    samples = evaluation.load_real_samples()
    samples.append(sample.model_dump())
    _save_real_samples(samples)
    audit(
        "feedback.real_sample.convert",
        "rule_feedback",
        rule_id,
        {"sample_id": sample.sample_id, "action": action, "examples": len(examples)},
        store=store,
    )
    return sample


@router.post(
    "/feedback/rule-improvements/{rule_id}/rule-candidate",
    response_model=RuleCandidateItem,
)
def convert_rule_feedback_to_candidate(
    rule_id: str,
    body: FeedbackConvertRequest | None = None,
    store: Any = Depends(get_store),
) -> RuleCandidateItem:
    """把某条规则的人工反馈沉淀为待评审规则候选。"""
    item = _rule_improvement_item(rule_id, store)
    action = body.action if body and body.action else item.action
    examples = _feedback_examples_for_rule(rule_id, action, store)
    candidate = RuleCandidateItem(
        candidate_id=f"cand-{uuid.uuid4().hex[:10]}",
        rule_id=rule_id,
        title=item.title,
        action=action,
        priority=item.priority,
        recommendation=item.recommendation,
        examples=examples[:5],
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    candidates = evaluation.load_rule_candidates()
    candidates.append(candidate.model_dump())
    _save_rule_candidates(candidates)
    audit(
        "feedback.rule_candidate.create",
        "rule_feedback",
        rule_id,
        {"candidate_id": candidate.candidate_id, "action": action, "examples": len(candidate.examples)},
        store=store,
    )
    return candidate


@router.get("/feedback/rule-candidates", response_model=list[RuleCandidateItem])
def list_rule_candidates(status: str = "open") -> list[RuleCandidateItem]:
    """列出由人工反馈沉淀出的规则候选；默认只返回待评审队列。"""
    if status not in {"open", "accepted", "rejected", "all"}:
        raise HTTPException(status_code=400, detail="不支持的候选状态")
    candidates = [
        RuleCandidateItem.model_validate(candidate)
        for candidate in reversed(evaluation.load_rule_candidates())
    ]
    if status == "all":
        return candidates
    return [candidate for candidate in candidates if candidate.status == status]


@router.post(
    "/feedback/rule-candidates/{candidate_id}/accept",
    response_model=RuleCandidateDecisionResult,
)
def accept_rule_candidate(
    candidate_id: str,
    agent: Any = Depends(get_agent),
    store: Any = Depends(get_store),
) -> RuleCandidateDecisionResult:
    """采纳规则候选,更新运行时规则并保存一个可回滚版本。"""
    candidates, index, candidate = _candidate_record(candidate_id)
    if candidate.status != "open":
        raise HTTPException(status_code=400, detail="规则候选已处理")

    updated_rule = _apply_candidate_to_rule(candidate, agent)
    if updated_rule is None:
        raise HTTPException(status_code=404, detail="候选对应规则不存在")

    version = agent.rule_engine.save_version(f"采纳规则候选 {candidate.candidate_id}: {candidate.title}")
    candidates[index]["status"] = "accepted"
    _save_rule_candidates(candidates)
    audit(
        "feedback.rule_candidate.accept",
        "rule_candidate",
        candidate_id,
        {
            "rule_id": candidate.rule_id,
            "action": candidate.action,
            "version_id": version["version_id"],
        },
        store=store,
    )
    return RuleCandidateDecisionResult(
        candidate=RuleCandidateItem.model_validate(candidates[index]),
        updated_rule=RuleListItem(**updated_rule),
        version=version,
        message="已采纳候选并保存规则版本",
    )


@router.post(
    "/feedback/rule-candidates/{candidate_id}/reject",
    response_model=RuleCandidateDecisionResult,
)
def reject_rule_candidate(
    candidate_id: str,
    store: Any = Depends(get_store),
) -> RuleCandidateDecisionResult:
    """驳回规则候选,保留审计记录但不更新规则。"""
    candidates, index, candidate = _candidate_record(candidate_id)
    if candidate.status != "open":
        raise HTTPException(status_code=400, detail="规则候选已处理")
    candidates[index]["status"] = "rejected"
    _save_rule_candidates(candidates)
    audit(
        "feedback.rule_candidate.reject",
        "rule_candidate",
        candidate_id,
        {"rule_id": candidate.rule_id, "action": candidate.action},
        store=store,
    )
    return RuleCandidateDecisionResult(
        candidate=RuleCandidateItem.model_validate(candidates[index]),
        message="已驳回规则候选",
    )


def _rule_improvement_item(rule_id: str, store: Any) -> RuleImprovementItem:
    for item in rule_improvements(store=store):
        if item.rule_id == rule_id:
            return item
    raise HTTPException(status_code=404, detail="规则反馈不存在")


def _candidate_record(candidate_id: str) -> tuple[list[dict[str, Any]], int, RuleCandidateItem]:
    candidates = evaluation.load_rule_candidates()
    for index, candidate in enumerate(candidates):
        if str(candidate.get("candidate_id")) == candidate_id:
            return candidates, index, RuleCandidateItem.model_validate(candidate)
    raise HTTPException(status_code=404, detail="规则候选不存在")


def _apply_candidate_to_rule(candidate: RuleCandidateItem, agent: Any) -> dict | None:
    rules = {rule["id"]: rule for rule in agent.rule_engine.list_rules()}
    rule = rules.get(candidate.rule_id)
    if rule is None:
        return None

    update: dict[str, Any] = {}
    patterns = [_example_pattern(example) for example in candidate.examples]
    patterns = [pattern for pattern in patterns if pattern]
    if candidate.action == "narrow":
        # presence 规则匹配只看 keywords 是否全部缺失,不读 none_of(仅 pattern
        # 规则编译并应用 none_of),对缺失类规则收窄误报的确定性动作是降一档
        # 风险等级,既生效又不会误伤真实缺失检出。
        if rule.get("type") == "presence":
            update["risk_level"] = _lower_risk(rule.get("risk_level", "medium"))
        else:
            update["none_of"] = _merge_unique(rule.get("none_of", []), patterns)
    elif candidate.action == "promote":
        update["any_of"] = _merge_unique(rule.get("any_of", []), patterns)

    note = f"人工反馈迭代({candidate.candidate_id}): {candidate.recommendation}"
    update["suggestion"] = _append_iteration_note(str(rule.get("suggestion", "")), note)
    return agent.rule_engine.update_rule(candidate.rule_id, update)


def _lower_risk(risk_level: str) -> str:
    """将风险等级降一档:high -> medium -> low -> info,info 保持不变。"""
    order = ["high", "medium", "low", "info"]
    try:
        idx = order.index(risk_level)
    except ValueError:
        return risk_level
    return order[min(idx + 1, len(order) - 1)]


def _example_pattern(example: str) -> str:
    text = " ".join(example.split())
    if not text:
        return ""
    return re.escape(text[:180])


def _merge_unique(existing: list[str], additions: list[str]) -> list[str]:
    out = [str(item) for item in existing if str(item).strip()]
    seen = set(out)
    for item in additions:
        if item not in seen:
            out.append(item)
            seen.add(item)
    return out


def _append_iteration_note(suggestion: str, note: str) -> str:
    if note in suggestion:
        return suggestion
    return f"{suggestion}\n{note}".strip()


def _feedback_examples_for_rule(rule_id: str, action: str, store: Any) -> list[str]:
    target_statuses = (
        {"dismissed"}
        if action == "narrow"
        else {"confirmed", "resolved"}
    )
    examples: list[str] = []
    for report in list_stored_reports(store=store):
        clauses = {clause.id: clause.text for clause in report.clauses}
        for finding in report.findings:
            if finding.evidence.rule_id != rule_id:
                continue
            if finding.review_status.value not in target_statuses:
                continue
            # 只用真实合同文本(条款正文或命中引用)。不回退到 finding.detail,
            # 否则缺失类发现的固定模板文案("未检测到「…」相关内容…")会被当作
            # 收窄样本写进 none_of,永远无法命中真实合同,污染 pattern 规则。
            text = clauses.get(finding.clause_id or "") or finding.evidence.quote or ""
            text = text.strip()
            if text:
                examples.append(text)
    return _unique_examples(examples)


def _unique_examples(examples: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for text in examples:
        key = " ".join(text.split())
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
    return out[:10]

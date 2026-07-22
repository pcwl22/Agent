"""Human-feedback summaries, conversion, and rule-candidate routes."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app import evaluation
from app.api_helpers import audit, audit_record, list_stored_reports
from app.auth import ActorContext, require_api_key, require_scopes
from app.dependencies import get_tenant_store
from app.routers.evaluation_support import (
    load_rule_candidates,
    load_rule_candidates_page,
    transition_candidate_or_http,
)
from app.schemas import (
    FeedbackConvertRequest,
    FeedbackSummary,
    RealSampleItem,
    RealSampleLabelProvenance,
    RuleCandidateDecisionResult,
    RuleCandidateItem,
    RuleImprovementItem,
    CursorPage,
)
from app.services import dlp
from app.services import feedback as feedback_service
from app.services.real_sample_labels import real_sample_label_fingerprint
from app.postgres_store import AuditWriteError

router = APIRouter()


@router.get(
    "/feedback/summary",
    response_model=FeedbackSummary,
    dependencies=[Depends(require_scopes("evaluation:read"))],
)
def feedback_summary(store: Any = Depends(get_tenant_store)) -> FeedbackSummary:
    """汇总人工审查反馈,用于规则持续改进。"""
    reports = list_stored_reports(store=store)
    findings = [finding for report in reports for finding in report.findings]
    status_counts = {"pending": 0, "confirmed": 0, "dismissed": 0, "resolved": 0}
    for finding in findings:
        status = finding.review_status.value
        status_counts[status] = status_counts.get(status, 0) + 1

    span_findings = [f for f in findings if f.evidence.source_type.value == "span"]
    rule_findings = [
        f for f in findings if f.evidence.rule_id and f.evidence.source_type.value != "span"
    ]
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
        rule_total=sum(
            1
            for f in rule_findings
            if f.review_status.value in {"pending", "confirmed", "dismissed"}
        ),
        rule_pending=sum(1 for f in rule_findings if f.review_status.value == "pending"),
        rule_confirmed=sum(1 for f in rule_findings if f.review_status.value == "confirmed"),
        rule_dismissed=sum(1 for f in rule_findings if f.review_status.value == "dismissed"),
    )


@router.get(
    "/feedback/rule-improvements",
    response_model=list[RuleImprovementItem],
    dependencies=[Depends(require_scopes("evaluation:read"))],
)
def rule_improvements(store: Any = Depends(get_tenant_store)) -> list[RuleImprovementItem]:
    """按人工审查状态生成可排序的规则优化队列。"""
    return feedback_service.rule_improvements(store)


def _rule_improvement_item(rule_id: str, store: Any) -> RuleImprovementItem:
    for item in rule_improvements(store=store):
        if item.rule_id == rule_id:
            return item
    raise HTTPException(status_code=404, detail="规则反馈不存在")


@router.post(
    "/feedback/rule-improvements/{rule_id}/real-sample",
    response_model=RealSampleItem,
    dependencies=[Depends(require_scopes("evaluation:write"))],
)
def convert_rule_feedback_to_real_sample(
    rule_id: str,
    body: FeedbackConvertRequest | None = None,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> RealSampleItem:
    """把某条规则的人工反馈一键沉淀为真实样本。"""
    item = _rule_improvement_item(rule_id, store)
    action = body.action if body and body.action else item.action
    evidence = feedback_service.feedback_evidence_for_rule(rule_id, action, store)
    protected = dlp.protect_examples(
        [entry["text"] for entry in evidence],
        source_refs=[entry["source_ref"] for entry in evidence],
        limit=10,
    )
    if not protected.examples:
        raise HTTPException(status_code=400, detail="没有可沉淀的人工反馈片段")
    created_at = datetime.now(timezone.utc).isoformat()
    sample = RealSampleItem(
        sample_id=f"real-{uuid.uuid4().hex[:10]}",
        name=f"反馈沉淀-{item.title}",
        source_label=f"feedback:{action}",
        redacted_text="\n\n".join(protected.examples),
        expected_rule_ids=[rule_id] if action != "narrow" else [],
        must_not_hit=[rule_id] if action == "narrow" else [],
        example_fingerprints=protected.fingerprints,
        source_refs=protected.source_refs,
        split="train",
        label_provenance=RealSampleLabelProvenance(
            policy="partial",
            status="provisional",
            source="feedback",
            derived_from_prediction=True,
            label_fingerprint=real_sample_label_fingerprint(
                "\n\n".join(protected.examples),
                [rule_id] if action != "narrow" else [],
                [rule_id] if action == "narrow" else [],
            ),
            labeled_by=actor_context.actor_id,
            labeled_at=created_at,
        ),
        created_at=created_at,
    )
    audit_entry = audit_record(
        "feedback.real_sample.convert",
        "rule_feedback",
        rule_id,
        {"sample_id": sample.sample_id, "action": action, "examples": len(protected.examples)},
        actor=actor_context,
    )
    atomic_create = getattr(store, "create_real_sample_with_audit", None)
    if callable(atomic_create):
        try:
            persisted = atomic_create(sample.model_dump(), audit_entry)
        except AuditWriteError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        sample = RealSampleItem.model_validate(persisted)
    elif hasattr(store, "create_real_sample"):
        store.create_real_sample(sample.model_dump())
    else:
        evaluation.mutate_real_samples(lambda samples: samples.append(sample.model_dump()))
    if not callable(atomic_create):
        audit(
            "feedback.real_sample.convert",
            "rule_feedback",
            rule_id,
            {"sample_id": sample.sample_id, "action": action, "examples": len(protected.examples)},
            store=store,
            actor=actor_context,
        )
    return sample


@router.post(
    "/feedback/rule-improvements/{rule_id}/rule-candidate",
    response_model=RuleCandidateItem,
    dependencies=[Depends(require_scopes("evaluation:write"))],
)
def convert_rule_feedback_to_candidate(
    rule_id: str,
    body: FeedbackConvertRequest | None = None,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> RuleCandidateItem:
    """把某条规则的人工反馈沉淀为待评审规则候选。"""
    item = _rule_improvement_item(rule_id, store)
    action = body.action if body and body.action else item.action
    evidence = feedback_service.feedback_evidence_for_rule(rule_id, action, store)
    protected = dlp.protect_examples(
        [entry["text"] for entry in evidence],
        source_refs=[entry["source_ref"] for entry in evidence],
    )
    if not protected.examples:
        raise HTTPException(status_code=400, detail="没有可沉淀的人工反馈片段")
    candidate = RuleCandidateItem(
        candidate_id=f"cand-{uuid.uuid4().hex[:10]}",
        rule_id=rule_id,
        title=dlp.redact_text(item.title),
        action=action,
        priority=item.priority,
        recommendation=dlp.redact_text(item.recommendation),
        examples=protected.examples,
        example_fingerprints=protected.fingerprints,
        source_refs=protected.source_refs,
        created_by=actor_context.actor_id,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    audit_entry = audit_record(
        "feedback.rule_candidate.create",
        "rule_feedback",
        rule_id,
        {"candidate_id": candidate.candidate_id, "action": action, "examples": len(candidate.examples)},
        actor=actor_context,
    )
    atomic_create = getattr(store, "create_rule_candidate_with_audit", None)
    if callable(atomic_create):
        try:
            persisted = atomic_create(candidate.model_dump(), audit_entry)
        except AuditWriteError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        candidate = RuleCandidateItem.model_validate(persisted)
    elif hasattr(store, "create_rule_candidate"):
        store.create_rule_candidate(candidate.model_dump())
    else:
        evaluation.mutate_rule_candidates(
            lambda candidates: candidates.append(candidate.model_dump())
        )
    if not callable(atomic_create):
        audit(
            "feedback.rule_candidate.create",
            "rule_feedback",
            rule_id,
            {"candidate_id": candidate.candidate_id, "action": action, "examples": len(candidate.examples)},
            store=store,
            actor=actor_context,
        )
    return candidate


@router.get(
    "/feedback/rule-candidates",
    response_model=CursorPage[RuleCandidateItem],
    dependencies=[Depends(require_scopes("evaluation:read"))],
)
def list_rule_candidates(
    status: str = "open",
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    store: Any = Depends(get_tenant_store),
) -> CursorPage[RuleCandidateItem]:
    """列出由人工反馈沉淀出的规则候选；默认只返回待评审队列。"""
    if status not in {"open", "accepted", "rejected", "all"}:
        raise HTTPException(status_code=400, detail="不支持的候选状态")
    try:
        page = load_rule_candidates_page(store, status=status, limit=limit, cursor=cursor)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CursorPage[RuleCandidateItem](
        items=[RuleCandidateItem.model_validate(candidate) for candidate in page["items"]],
        next_cursor=page["next_cursor"],
        has_more=page["has_more"],
    )


@router.post(
    "/feedback/rule-candidates/{candidate_id}/accept",
    response_model=RuleCandidateDecisionResult,
    responses={409: {"description": "旧采纳入口已停用，候选必须通过迭代质量门禁"}},
)
def accept_rule_candidate(candidate_id: str) -> RuleCandidateDecisionResult:
    """拒绝绕过隔离评估、质量门禁和审批状态机直接采纳候选。"""
    raise HTTPException(
        status_code=409,
        detail=(
            f"规则候选 {candidate_id} 不能通过旧接口直接采纳；"
            "请使用 POST /iterations 创建迭代并通过质量门禁后晋级"
        ),
    )


@router.post(
    "/feedback/rule-candidates/{candidate_id}/reject",
    response_model=RuleCandidateDecisionResult,
    dependencies=[Depends(require_scopes("evaluation:write"))],
)
def reject_rule_candidate(
    candidate_id: str,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> RuleCandidateDecisionResult:
    """驳回规则候选,保留审计记录但不更新规则。"""
    current = next(
        (item for item in load_rule_candidates(store, status="all") if item.get("candidate_id") == candidate_id),
        None,
    )
    if current is None:
        raise HTTPException(status_code=404, detail="规则候选不存在")
    audit_entry = audit_record(
        "feedback.rule_candidate.reject",
        "rule_candidate",
        candidate_id,
        {"rule_id": current.get("rule_id"), "action": current.get("action")},
        actor=actor_context,
    )
    atomic_transition = getattr(store, "transition_rule_candidate_with_audit", None)
    if callable(atomic_transition):
        try:
            persisted = atomic_transition(candidate_id, "open", "rejected", audit_entry)
        except AuditWriteError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if persisted is None:
            raise HTTPException(status_code=409, detail="规则候选状态已变化，请刷新后重试")
        candidate = RuleCandidateItem.model_validate(persisted)
    else:
        candidate = transition_candidate_or_http(candidate_id, "open", "rejected", store)
        audit(
            "feedback.rule_candidate.reject",
            "rule_candidate",
            candidate_id,
            {"rule_id": candidate.rule_id, "action": candidate.action},
            store=store,
            actor=actor_context,
        )
    return RuleCandidateDecisionResult(candidate=candidate, message="已驳回规则候选")

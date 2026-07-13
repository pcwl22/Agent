"""Evaluation and feedback routes."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app import evaluation
from app.api_helpers import audit, list_stored_reports
from app.auth import ActorContext, require_api_key, require_roles, require_scopes
from app.dependencies import get_tenant_agent, get_tenant_store
from app.schemas import (
    EvaluationSummary,
    FeedbackConvertRequest,
    FeedbackSummary,
    RealSampleCreate,
    RealSampleItem,
    RealSampleLabelProvenance,
    RealSampleUpdate,
    RealSampleVerifyRequest,
    RuleCandidateDecisionResult,
    RuleCandidateItem,
    RuleImprovementItem,
)
from app.services import feedback as feedback_service
from app.services import dlp
from app.services.real_sample_labels import (
    normalize_rule_ids,
    real_sample_label_fingerprint,
)

router = APIRouter(dependencies=[Depends(require_api_key)])


def _save_real_samples(samples: list[dict]) -> None:
    evaluation.save_real_samples(samples)


def _save_rule_candidates(candidates: list[dict]) -> None:
    evaluation.save_rule_candidates(candidates)


@router.get("/evaluation/summary", response_model=EvaluationSummary)
def evaluation_summary(
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> EvaluationSummary:
    """返回样本评估预览,不写入趋势记录。"""
    samples = _load_real_samples(store)
    return evaluation.build_evaluation_summary(
        agent=agent,
        samples=_eligible_verified_real_samples(samples),
        trend=_load_evaluation_trend(store),
    )


@router.post("/evaluation/runs", response_model=EvaluationSummary)
def create_evaluation_run(
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> EvaluationSummary:
    """执行评估并记录一次不可变趋势快照。"""
    samples = _load_real_samples(store)
    eligible_samples = _eligible_verified_real_samples(samples)
    summary = evaluation.build_evaluation_summary(
        agent=agent,
        samples=eligible_samples,
        trend=_load_evaluation_trend(store),
    )
    run = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "cases": summary.cases,
        "passed": summary.passed,
        "failed": summary.failed,
        "average_recall": summary.average_recall,
        "missed": summary.missed,
        "violations": summary.violations,
        "unexpected": summary.unexpected,
    }
    if hasattr(store, "record_evaluation_run"):
        store.record_evaluation_run(run)
    else:
        evaluation.record_evaluation_run(summary)
    audit(
        "evaluation.run.create",
        "evaluation_run",
        datetime.now(timezone.utc).isoformat(),
        {
            "cases": summary.cases,
            "failed": summary.failed,
            "unexpected": summary.unexpected,
            "real_samples_observed": len(samples),
            "real_samples_eligible": len(eligible_samples),
        },
        store=store,
    )
    return summary


@router.delete(
    "/evaluation/runs",
    dependencies=[Depends(require_scopes("evaluation:write"))],
)
def reset_evaluation_runs(
    store: Any = Depends(get_tenant_store),
) -> dict[str, str]:
    """清空评估趋势记录，不影响真实样本、规则和反馈数据。"""
    if hasattr(store, "reset_evaluation_runs"):
        store.reset_evaluation_runs()
    else:
        evaluation.reset_evaluation_runs()
    audit(
        "evaluation.run.reset",
        "evaluation_run",
        "all",
        {},
        store=store,
    )
    return {"status": "reset"}


@router.post("/evaluation/real-samples", response_model=RealSampleItem)
def create_real_sample(
    body: RealSampleCreate,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> RealSampleItem:
    """登记一条真实合同脱敏评估样本。"""
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="样本文本为空")
    protected = dlp.protect_examples([body.text])
    if not protected.examples:
        raise HTTPException(status_code=400, detail="样本文本为空")
    labeled_at = datetime.now(timezone.utc).isoformat()
    sample = RealSampleItem(
        sample_id=f"real-{uuid.uuid4().hex[:10]}",
        name=dlp.redact_text(body.name.strip()) or "未命名真实样本",
        source_label=dlp.redact_text(body.source_label.strip()) or "manual",
        redacted_text=protected.examples[0],
        expected_rule_ids=body.expected_rule_ids,
        must_not_hit=body.must_not_hit,
        example_fingerprints=protected.fingerprints,
        source_refs=protected.source_refs,
        split="quarantine",
        label_provenance=_manual_sample_provenance(
            redacted_text=protected.examples[0],
            expected_rule_ids=body.expected_rule_ids,
            must_not_hit=body.must_not_hit,
            labeled_by=actor_context.actor_id,
            labeled_at=labeled_at,
        ),
        created_at=labeled_at,
    )
    if hasattr(store, "create_real_sample"):
        store.create_real_sample(sample.model_dump())
    else:
        evaluation.mutate_real_samples(lambda samples: samples.append(sample.model_dump()))
    audit(
        "evaluation.real_sample.create",
        "real_sample",
        sample.sample_id,
        {"name": sample.name, "source_label": sample.source_label},
        store=store,
        actor=actor_context,
    )
    return sample


@router.patch("/evaluation/real-samples/{sample_id}", response_model=RealSampleItem)
def update_real_sample(
    sample_id: str,
    body: RealSampleUpdate,
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> RealSampleItem:
    """编辑一条真实合同脱敏评估样本。"""
    def mutate(samples: list[dict[str, Any]]) -> RealSampleItem:
        for index, sample in enumerate(samples):
            if str(sample.get("sample_id")) != sample_id:
                continue
            item = RealSampleItem.model_validate(sample)
            item = _apply_real_sample_update(item, body, actor_context)
            samples[index] = item.model_dump()
            return item
        raise HTTPException(status_code=404, detail="真实样本不存在")

    if hasattr(store, "update_real_sample"):
        current = next(
            (item for item in _load_real_samples(store) if str(item.get("sample_id")) == sample_id),
            None,
        )
        if current is None:
            raise HTTPException(status_code=404, detail="真实样本不存在")
        item = RealSampleItem.model_validate(current)
        expected_label_fingerprint = item.label_provenance.label_fingerprint
        item = _apply_real_sample_update(item, body, actor_context)
        governed_label_changed = (
            item.label_provenance.label_fingerprint != expected_label_fingerprint
        )
        updates: dict[str, Any] = {}
        if body.name is not None:
            updates["name"] = item.name
        if body.source_label is not None:
            updates["source_label"] = item.source_label
        if governed_label_changed:
            updates.update(
                {
                    "redacted_text": item.redacted_text,
                    "expected_rule_ids": item.expected_rule_ids,
                    "must_not_hit": item.must_not_hit,
                    "example_fingerprints": item.example_fingerprints,
                    "split": item.split,
                    "label_provenance": item.label_provenance.model_dump(),
                }
            )
        if governed_label_changed and hasattr(
            store, "update_real_sample_if_label_fingerprint"
        ):
            persisted = store.update_real_sample_if_label_fingerprint(
                sample_id,
                expected_label_fingerprint,
                updates,
            )
            if persisted is None:
                raise HTTPException(
                    status_code=409,
                    detail="样本已被其他主体修改，请刷新后重试",
                )
        else:
            persisted = store.update_real_sample(sample_id, updates)
        if persisted is None:
            raise HTTPException(status_code=404, detail="真实样本不存在")
        item = RealSampleItem.model_validate(persisted)
    else:
        item = evaluation.mutate_real_samples(mutate)
    audit(
        "evaluation.real_sample.update",
        "real_sample",
        sample_id,
        {"name": item.name, "source_label": item.source_label},
        store=store,
        actor=actor_context,
    )
    return item


@router.post(
    "/evaluation/real-samples/{sample_id}/verify",
    response_model=RealSampleItem,
    dependencies=[Depends(require_scopes("evaluation:verify"))],
)
def verify_real_sample(
    sample_id: str,
    body: RealSampleVerifyRequest,
    actor_context: ActorContext = Depends(
        require_roles("evaluation_curator", "system_admin")
    ),
    store: Any = Depends(get_tenant_store),
) -> RealSampleItem:
    """Promote an independently labeled sample into validation or holdout."""
    current = next(
        (item for item in _load_real_samples(store) if str(item.get("sample_id")) == sample_id),
        None,
    )
    if current is None:
        raise HTTPException(status_code=404, detail="真实样本不存在")
    item = RealSampleItem.model_validate(current)
    if item.label_provenance.derived_from_prediction is not False:
        raise HTTPException(status_code=409, detail="prediction-derived 或未知来源标签不能验证")
    if not item.expected_rule_ids and not item.must_not_hit:
        raise HTTPException(status_code=409, detail="无标签样本不能验证")
    if body.expected_label_fingerprint != item.label_provenance.label_fingerprint:
        raise HTTPException(status_code=409, detail="标签已变化，请刷新样本后重新验证")
    if not item.label_provenance.labeled_by or not item.label_provenance.labeled_at:
        raise HTTPException(status_code=409, detail="缺少可验证的独立标注主体")
    if actor_context.actor_id == item.label_provenance.labeled_by:
        raise HTTPException(status_code=409, detail="标注者不能验证自己的标签")
    item.split = body.split
    item.label_provenance = RealSampleLabelProvenance(
        policy="complete",
        status="verified",
        source=item.label_provenance.source,
        derived_from_prediction=False,
        label_fingerprint=item.label_provenance.label_fingerprint,
        labeled_by=item.label_provenance.labeled_by,
        labeled_at=item.label_provenance.labeled_at,
        verified_by=actor_context.actor_id,
        verified_at=datetime.now(timezone.utc).isoformat(),
    )
    verification_updates = {
        "split": item.split,
        "label_provenance": item.label_provenance.model_dump(),
    }
    if hasattr(store, "update_real_sample_if_label_fingerprint"):
        persisted = store.update_real_sample_if_label_fingerprint(
            sample_id,
            body.expected_label_fingerprint,
            verification_updates,
        )
        if persisted is None:
            raise HTTPException(status_code=409, detail="标签已变化，请刷新样本后重新验证")
        item = RealSampleItem.model_validate(persisted)
    elif hasattr(store, "update_real_sample"):
        persisted = store.update_real_sample(sample_id, verification_updates)
        if persisted is None:
            raise HTTPException(status_code=404, detail="真实样本不存在")
        item = RealSampleItem.model_validate(persisted)
    else:
        def mutate(samples: list[dict[str, Any]]) -> RealSampleItem:
            for index, sample in enumerate(samples):
                if str(sample.get("sample_id")) == sample_id:
                    samples[index] = item.model_dump()
                    return item
            raise HTTPException(status_code=404, detail="真实样本不存在")

        item = evaluation.mutate_real_samples(mutate)
    audit(
        "evaluation.real_sample.verify",
        "real_sample",
        sample_id,
        {"split": item.split, "label_policy": item.label_provenance.policy},
        store=store,
        actor=actor_context,
    )
    return item


@router.delete(
    "/evaluation/real-samples/{sample_id}",
    dependencies=[Depends(require_scopes("evaluation:write"))],
)
def delete_real_sample(
    sample_id: str,
    store: Any = Depends(get_tenant_store),
) -> dict[str, str]:
    """删除一条真实合同脱敏评估样本。"""
    def mutate(samples: list[dict[str, Any]]) -> None:
        for index, sample in enumerate(samples):
            if str(sample.get("sample_id")) == sample_id:
                samples.pop(index)
                return
        raise HTTPException(status_code=404, detail="真实样本不存在")

    if hasattr(store, "delete_real_sample"):
        if not store.delete_real_sample(sample_id):
            raise HTTPException(status_code=404, detail="真实样本不存在")
    else:
        evaluation.mutate_real_samples(mutate)
    audit(
        "evaluation.real_sample.delete",
        "real_sample",
        sample_id,
        {"sample_id": sample_id},
        store=store,
    )
    return {"status": "deleted"}


@router.get("/evaluation/real-samples", response_model=list[RealSampleItem])
def list_real_samples(
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> list[RealSampleItem]:
    """列出已登记的真实合同脱敏样本。"""
    items = [RealSampleItem.model_validate(item) for item in _load_real_samples(store)]
    if actor_context.roles.isdisjoint({"evaluation_curator", "system_admin"}):
        items = [item for item in items if item.split != "holdout"]
    return items


@router.get("/evaluation/real-samples/summary", response_model=EvaluationSummary)
def real_samples_summary(
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> EvaluationSummary:
    """对真实合同脱敏样本运行规则评估。"""
    samples = _eligible_verified_real_samples(
        _load_real_samples(store),
        allowed_splits=frozenset({"validation"}),
    )
    return evaluation.build_summary_from_cases(
        samples,
        trend=[],
        agent=agent,
    )


@router.get("/feedback/summary", response_model=FeedbackSummary)
def feedback_summary(store: Any = Depends(get_tenant_store)) -> FeedbackSummary:
    """汇总人工审查反馈,用于规则持续改进。"""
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
    rule_findings = [
        f
        for f in findings
        if f.evidence.rule_id and f.evidence.source_type.value != "span"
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


def _rate(part: int, total: int) -> float:
    return feedback_service.rate(part, total)


def _rule_feedback_decision(
    *,
    total: int,
    confirmed: int,
    dismissed: int,
    pending: int,
) -> tuple[str, str, str]:
    return feedback_service.rule_feedback_decision(
        total=total,
        confirmed=confirmed,
        dismissed=dismissed,
        pending=pending,
    )


@router.get("/feedback/rule-improvements", response_model=list[RuleImprovementItem])
def rule_improvements(store: Any = Depends(get_tenant_store)) -> list[RuleImprovementItem]:
    """按人工审查状态生成可排序的规则优化队列。"""
    return feedback_service.rule_improvements(store)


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
            labeled_at=datetime.now(timezone.utc).isoformat(),
        ),
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    if hasattr(store, "create_real_sample"):
        store.create_real_sample(sample.model_dump())
    else:
        evaluation.mutate_real_samples(lambda samples: samples.append(sample.model_dump()))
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
    if hasattr(store, "create_rule_candidate"):
        store.create_rule_candidate(candidate.model_dump())
    else:
        evaluation.mutate_rule_candidates(
            lambda candidates: candidates.append(candidate.model_dump())
        )
    audit(
        "feedback.rule_candidate.create",
        "rule_feedback",
        rule_id,
        {"candidate_id": candidate.candidate_id, "action": action, "examples": len(candidate.examples)},
        store=store,
        actor=actor_context,
    )
    return candidate


@router.get("/feedback/rule-candidates", response_model=list[RuleCandidateItem])
def list_rule_candidates(
    status: str = "open",
    store: Any = Depends(get_tenant_store),
) -> list[RuleCandidateItem]:
    """列出由人工反馈沉淀出的规则候选；默认只返回待评审队列。"""
    if status not in {"open", "accepted", "rejected", "all"}:
        raise HTTPException(status_code=400, detail="不支持的候选状态")
    candidates = [
        RuleCandidateItem.model_validate(candidate)
        for candidate in _load_rule_candidates(store, status="all")
    ]
    if status == "all":
        return candidates
    return [candidate for candidate in candidates if candidate.status == status]


@router.post(
    "/feedback/rule-candidates/{candidate_id}/accept",
    response_model=RuleCandidateDecisionResult,
    responses={409: {"description": "旧采纳入口已停用，候选必须通过迭代质量门禁"}},
)
def accept_rule_candidate(
    candidate_id: str,
) -> RuleCandidateDecisionResult:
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
    store: Any = Depends(get_tenant_store),
) -> RuleCandidateDecisionResult:
    """驳回规则候选,保留审计记录但不更新规则。"""
    candidate = _transition_candidate_or_http(candidate_id, "open", "rejected", store)
    audit(
        "feedback.rule_candidate.reject",
        "rule_candidate",
        candidate_id,
        {"rule_id": candidate.rule_id, "action": candidate.action},
        store=store,
    )
    return RuleCandidateDecisionResult(
        candidate=candidate,
        message="已驳回规则候选",
    )


def _rule_improvement_item(rule_id: str, store: Any) -> RuleImprovementItem:
    for item in rule_improvements(store=store):
        if item.rule_id == rule_id:
            return item
    raise HTTPException(status_code=404, detail="规则反馈不存在")


def _transition_candidate_or_http(
    candidate_id: str,
    expected_status: str,
    new_status: str,
    store: Any,
) -> RuleCandidateItem:
    try:
        candidate = _transition_candidate(candidate_id, expected_status, new_status, store)
    except evaluation.EvaluationRecordNotFound as exc:
        raise HTTPException(status_code=404, detail="规则候选不存在") from exc
    except evaluation.EvaluationStateConflict as exc:
        raise HTTPException(status_code=400, detail="规则候选已处理") from exc
    return RuleCandidateItem.model_validate(candidate)


def _load_real_samples(store: Any) -> list[dict[str, Any]]:
    if hasattr(store, "list_real_samples"):
        return store.list_real_samples()
    return evaluation.load_real_samples()


def _eligible_verified_real_samples(
    samples: list[dict[str, Any]],
    *,
    allowed_splits: frozenset[str] = frozenset({"validation", "holdout"}),
) -> list[dict[str, Any]]:
    eligible: list[dict[str, Any]] = []
    for raw_sample in samples:
        sample = RealSampleItem.model_validate(raw_sample)
        provenance = sample.label_provenance
        if sample.split not in allowed_splits:
            continue
        if provenance.status != "verified" or provenance.policy != "complete":
            continue
        if provenance.derived_from_prediction is not False:
            continue
        eligible.append(sample.model_dump())
    return eligible


def _load_evaluation_trend(store: Any, limit: int = 12) -> list[dict[str, Any]]:
    if hasattr(store, "list_evaluation_runs"):
        return store.list_evaluation_runs(limit=limit)
    return evaluation.load_evaluation_trend(limit=limit)


def _load_rule_candidates(store: Any, status: str = "all") -> list[dict[str, Any]]:
    if hasattr(store, "list_rule_candidates"):
        return store.list_rule_candidates(status=status)
    candidates = list(reversed(evaluation.load_rule_candidates()))
    if status == "all":
        return candidates
    return [item for item in candidates if str(item.get("status", "open")) == status]


def _transition_candidate(
    candidate_id: str,
    expected_status: str,
    new_status: str,
    store: Any,
) -> dict[str, Any]:
    if hasattr(store, "transition_rule_candidate"):
        candidate = store.transition_rule_candidate(candidate_id, expected_status, new_status)
        if candidate is not None:
            return candidate
        existing = next(
            (
                item
                for item in _load_rule_candidates(store, status="all")
                if str(item.get("candidate_id")) == candidate_id
            ),
            None,
        )
        if existing is None:
            raise evaluation.EvaluationRecordNotFound(candidate_id)
        raise evaluation.EvaluationStateConflict(candidate_id)
    return evaluation.transition_rule_candidate(
        candidate_id,
        expected_status=expected_status,
        new_status=new_status,
    )


def _manual_sample_provenance(
    *,
    redacted_text: str,
    expected_rule_ids: list[str],
    must_not_hit: list[str],
    labeled_by: str,
    labeled_at: str,
) -> RealSampleLabelProvenance:
    has_labels = bool(expected_rule_ids or must_not_hit)
    return RealSampleLabelProvenance(
        policy="partial" if has_labels else "unlabeled",
        status="provisional" if has_labels else "unlabeled",
        source="manual",
        derived_from_prediction=False,
        label_fingerprint=real_sample_label_fingerprint(
            redacted_text,
            expected_rule_ids,
            must_not_hit,
        ),
        labeled_by=labeled_by,
        labeled_at=labeled_at,
    )


def _apply_real_sample_update(
    item: RealSampleItem,
    body: RealSampleUpdate,
    actor_context: ActorContext,
) -> RealSampleItem:
    content_or_labels_changed = False
    if body.name is not None:
        item.name = dlp.redact_text(body.name.strip()) or "未命名真实样本"
    if body.source_label is not None:
        item.source_label = dlp.redact_text(body.source_label.strip()) or "manual"
    if body.text is not None:
        if not body.text.strip():
            raise HTTPException(status_code=400, detail="样本文本为空")
        protected = dlp.protect_examples([body.text])
        if not protected.examples:
            raise HTTPException(status_code=400, detail="样本文本为空")
        if dlp.fingerprint_text(protected.examples[0]) != dlp.fingerprint_text(
            item.redacted_text
        ):
            item.redacted_text = protected.examples[0]
            item.example_fingerprints = protected.fingerprints
            content_or_labels_changed = True
    if body.expected_rule_ids is not None:
        normalized = normalize_rule_ids(body.expected_rule_ids)
        if normalized != normalize_rule_ids(item.expected_rule_ids):
            item.expected_rule_ids = normalized
            content_or_labels_changed = True
    if body.must_not_hit is not None:
        normalized = normalize_rule_ids(body.must_not_hit)
        if normalized != normalize_rule_ids(item.must_not_hit):
            item.must_not_hit = normalized
            content_or_labels_changed = True
    if content_or_labels_changed:
        item.split = "quarantine"
        item.label_provenance = _manual_sample_provenance(
            redacted_text=item.redacted_text,
            expected_rule_ids=item.expected_rule_ids,
            must_not_hit=item.must_not_hit,
            labeled_by=actor_context.actor_id,
            labeled_at=datetime.now(timezone.utc).isoformat(),
        )
    return RealSampleItem.model_validate(item.model_dump())


def _feedback_examples_for_rule(rule_id: str, action: str, store: Any) -> list[str]:
    return feedback_service.feedback_examples_for_rule(rule_id, action, store)


def _unique_examples(examples: list[str]) -> list[str]:
    return feedback_service.unique_examples(examples)

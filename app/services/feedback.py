"""Feedback analysis and application workflows.

The workflow functions keep DLP, provenance, persistence and audit orchestration
out of FastAPI routers so the same use cases can be invoked by HTTP, workers,
or service-level tests.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TypedDict

from app.ports.views import StoreWithViews
from app import evaluation
from app.services.store_access import audit, audit_record
from app.auth import ActorContext
from app.services.store_access import list_stored_reports
from app.schemas import (
    RealSampleItem, RealSampleLabelProvenance, RuleCandidateItem,
    RuleFeedbackAction, RuleFeedbackPriority, RuleImprovementItem,
)
from app.services import dlp
from app.services.exceptions import ValidationError
from app.services.real_sample_labels import real_sample_label_fingerprint


@dataclass
class _RuleFeedbackBucket:
    rule_id: str
    title: str
    confirmed: int = 0
    dismissed: int = 0
    pending: int = 0


class FeedbackEvidence(TypedDict):
    text: str
    source_ref: str


def rule_improvements(store: StoreWithViews) -> list[RuleImprovementItem]:
    buckets: dict[str, _RuleFeedbackBucket] = {}
    for report in list_stored_reports(store=store):
        for finding in report.findings:
            rule_id = finding.evidence.rule_id
            if not rule_id or finding.evidence.source_type.value == "span":
                continue
            if finding.review_status.value not in {"pending", "confirmed", "dismissed"}:
                continue
            bucket = buckets.setdefault(
                rule_id,
                _RuleFeedbackBucket(rule_id=rule_id, title=finding.title),
            )
            if finding.review_status.value == "confirmed":
                bucket.confirmed += 1
            elif finding.review_status.value == "dismissed":
                bucket.dismissed += 1
            else:
                bucket.pending += 1

    items: list[RuleImprovementItem] = []
    for bucket in buckets.values():
        dismissed = bucket.dismissed
        confirmed = bucket.confirmed
        pending = bucket.pending
        total = confirmed + dismissed + pending
        if total == 0:
            continue
        priority, action, recommendation = rule_feedback_decision(
            total=total,
            confirmed=confirmed,
            dismissed=dismissed,
            pending=pending,
        )
        items.append(
            RuleImprovementItem(
                rule_id=bucket.rule_id,
                title=bucket.title,
                total=total,
                confirmed=confirmed,
                dismissed=dismissed,
                pending=pending,
                confirmed_rate=rate(confirmed, total),
                dismissed_rate=rate(dismissed, total),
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


def feedback_examples_for_rule(rule_id: str, action: str, store: StoreWithViews) -> list[str]:
    return unique_examples(
        [item["text"] for item in feedback_evidence_for_rule(rule_id, action, store)]
    )


def feedback_evidence_for_rule(rule_id: str, action: str, store: StoreWithViews) -> list[FeedbackEvidence]:
    """Return raw in-memory evidence plus content-free provenance references.

    Callers must pass ``text`` through the DLP persistence gate.  Keeping the
    extraction raw here allows the review UI and DLP detector to retain enough
    context while making the write boundary explicit.
    """
    target_statuses = {"dismissed"} if action == "narrow" else {"confirmed"}
    evidence: list[FeedbackEvidence] = []
    for report in list_stored_reports(store=store):
        clauses = {clause.id: clause.text for clause in report.clauses}
        for finding in report.findings:
            if finding.evidence.rule_id != rule_id:
                continue
            if finding.review_status.value not in target_statuses:
                continue
            text = clauses.get(finding.clause_id or "") or finding.evidence.quote or ""
            text = text.strip()
            if text:
                clause_ref = finding.clause_id or "quote"
                evidence.append(
                    {
                        "text": text,
                        "source_ref": (
                            f"report:{report.report_id}/finding:{finding.id}/clause:{clause_ref}"
                        ),
                    }
                )
    return evidence[:50]


def rate(part: int, total: int) -> float:
    return round(part / total, 2) if total else 0.0


def rule_feedback_decision(
    *, total: int, confirmed: int, dismissed: int, pending: int
) -> tuple[RuleFeedbackPriority, RuleFeedbackAction, str]:
    confirmed_rate = rate(confirmed, total)
    dismissed_rate = rate(dismissed, total)
    if dismissed >= 2 and dismissed_rate >= 0.5:
        priority: RuleFeedbackPriority = "high" if total >= 3 else "medium"
        return priority, "narrow", "误报占比较高，建议收窄触发条件、补充排除词或降低风险等级"
    if confirmed >= 2 and confirmed_rate >= 0.6:
        priority = "high" if confirmed >= 3 else "medium"
        return priority, "promote", "有效命中稳定，建议沉淀为高优先级样本并保留当前规则"
    if pending >= 2 and pending >= confirmed + dismissed:
        return "medium", "review", "待审查较多，建议先集中审查后再决定调参方向"
    return "low", "observe", "样本量仍少，建议继续积累人工审查记录"


def unique_examples(examples: list[str]) -> list[str]:
    seen: set[str] = set()
    output: list[str] = []
    for text in examples:
        key = " ".join(text.split())
        if key in seen:
            continue
        seen.add(key)
        output.append(text)
    return output[:10]


def convert_to_real_sample(
    *,
    rule_id: str,
    item: RuleImprovementItem,
    action: str,
    actor: ActorContext,
    store: StoreWithViews,
) -> RealSampleItem:
    """Convert reviewed rule evidence into isolated training data."""
    evidence = feedback_evidence_for_rule(rule_id, action, store)
    protected = dlp.protect_examples(
        [entry["text"] for entry in evidence],
        source_refs=[entry["source_ref"] for entry in evidence],
        limit=10,
    )
    if not protected.examples:
        raise ValidationError("没有可沉淀的人工反馈片段")

    expected_rule_ids = [rule_id] if action != "narrow" else []
    must_not_hit = [rule_id] if action == "narrow" else []
    text = "\n\n".join(protected.examples)
    created_at = datetime.now(timezone.utc).isoformat()
    sample = RealSampleItem(
        sample_id=f"real-{uuid.uuid4().hex[:10]}",
        name=f"反馈沉淀-{item.title}",
        source_label=f"feedback:{action}",
        redacted_text=text,
        expected_rule_ids=expected_rule_ids,
        must_not_hit=must_not_hit,
        example_fingerprints=protected.fingerprints,
        source_refs=protected.source_refs,
        split="train",
        label_provenance=RealSampleLabelProvenance(
            policy="partial",
            status="provisional",
            source="feedback",
            derived_from_prediction=True,
            label_fingerprint=real_sample_label_fingerprint(
                text, expected_rule_ids, must_not_hit
            ),
            labeled_by=actor.actor_id,
            labeled_at=datetime.now(timezone.utc).isoformat(),
        ),
        created_at=created_at,
    )
    audit_entry = audit_record(
        "feedback.real_sample.convert",
        "rule_feedback",
        rule_id,
        {"sample_id": sample.sample_id, "action": action, "examples": len(protected.examples)},
        actor=actor,
    )
    atomic_create = (
        store.views.samples.create_real_sample_with_audit
        if callable(getattr(store.views.samples, "create_real_sample_with_audit", None))
        else None
    )
    if callable(atomic_create):
        persisted = atomic_create(sample.model_dump(), audit_entry)
        sample = RealSampleItem.model_validate(persisted)
    elif hasattr(store.views.samples, "create_real_sample"):
        store.views.samples.create_real_sample(sample.model_dump())
    else:
        evaluation.mutate_real_samples(lambda samples: samples.append(sample.model_dump()))
    if not callable(atomic_create):
        audit(
            "feedback.real_sample.convert",
            "rule_feedback",
            rule_id,
            {"sample_id": sample.sample_id, "action": action, "examples": len(protected.examples)},
            store=store,
            actor=actor,
        )
    return sample


def convert_to_rule_candidate(
    *,
    rule_id: str,
    item: RuleImprovementItem,
    action: RuleFeedbackAction,
    actor: ActorContext,
    store: StoreWithViews,
) -> RuleCandidateItem:
    """Create a governed rule candidate from reviewed evidence."""
    evidence = feedback_evidence_for_rule(rule_id, action, store)
    protected = dlp.protect_examples(
        [entry["text"] for entry in evidence],
        source_refs=[entry["source_ref"] for entry in evidence],
    )
    if not protected.examples:
        raise ValidationError("没有可沉淀的人工反馈片段")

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
        created_by=actor.actor_id,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    audit_entry = audit_record(
        "feedback.rule_candidate.create",
        "rule_feedback",
        rule_id,
        {"candidate_id": candidate.candidate_id, "action": action, "examples": len(candidate.examples)},
        actor=actor,
    )
    atomic_create = (
        store.views.rules.create_rule_candidate_with_audit
        if callable(getattr(store.views.rules, "create_rule_candidate_with_audit", None))
        else None
    )
    if callable(atomic_create):
        persisted = atomic_create(candidate.model_dump(), audit_entry)
        return RuleCandidateItem.model_validate(persisted)
    if hasattr(store.views.rules, "create_rule_candidate"):
        store.views.rules.create_rule_candidate(candidate.model_dump())
    else:
        evaluation.mutate_rule_candidates(lambda candidates: candidates.append(candidate.model_dump()))
    audit(
        "feedback.rule_candidate.create",
        "rule_feedback",
        rule_id,
        {"candidate_id": candidate.candidate_id, "action": action, "examples": len(candidate.examples)},
        store=store,
        actor=actor,
    )
    return candidate

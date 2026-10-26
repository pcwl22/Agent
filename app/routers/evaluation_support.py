"""Shared persistence and label-governance helpers for evaluation routers."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from app import evaluation
from app.auth import ActorContext
from app.pagination import paginate_items
from app.schemas import (
    RealSampleItem,
    RealSampleLabelProvenance,
    RealSampleUpdate,
    RuleCandidateItem,
)
from app.services import dlp
from app.services.real_sample_labels import (
    normalize_rule_ids,
    overlapping_rule_ids,
    real_sample_label_fingerprint,
)


def load_real_samples(
    store: Any,
    *,
    limit: int | None = None,
    offset: int = 0,
    include_holdout: bool = True,
) -> list[dict[str, Any]]:
    if hasattr(store.views.samples, "list_real_samples"):
        try:
            return store.views.samples.list_real_samples(
                limit=limit,
                offset=offset,
                include_holdout=include_holdout,
            )
        except TypeError:
            samples = store.views.samples.list_real_samples()
    else:
        samples = evaluation.load_real_samples()
    if not include_holdout:
        samples = [item for item in samples if str(item.get("split", "quarantine")) != "holdout"]
    if limit is None:
        return samples
    return samples[max(0, offset):max(0, offset) + max(1, limit)]


def load_real_samples_page(
    store: Any,
    *,
    limit: int,
    cursor: str | None = None,
    include_holdout: bool = True,
) -> dict[str, Any]:
    if hasattr(store.views.samples, "list_real_samples_page"):
        return store.views.samples.list_real_samples_page(
            limit=limit,
            cursor=cursor,
            include_holdout=include_holdout,
        )
    if hasattr(store.views.samples, "list_real_samples"):
        try:
            samples = store.views.samples.list_real_samples(include_holdout=include_holdout)
        except TypeError:
            samples = store.views.samples.list_real_samples()
    else:
        samples = evaluation.load_real_samples()
    if not include_holdout:
        samples = [item for item in samples if str(item.get("split", "quarantine")) != "holdout"]
    return paginate_items(
        samples,
        limit=limit,
        cursor=cursor,
        id_key="sample_id",
        descending=False,
    )


def eligible_verified_real_samples(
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


def load_evaluation_trend(store: Any, limit: int = 12) -> list[dict[str, Any]]:
    if hasattr(store.views.evaluation, "list_evaluation_runs"):
        return store.views.evaluation.list_evaluation_runs(limit=limit)
    return evaluation.load_evaluation_trend(limit=limit)


def load_rule_candidates(
    store: Any,
    status: str = "all",
    *,
    limit: int | None = None,
    offset: int = 0,
) -> list[dict[str, Any]]:
    if hasattr(store.views.rules, "list_rule_candidates"):
        try:
            return store.views.rules.list_rule_candidates(status=status, limit=limit, offset=offset)
        except TypeError:
            candidates = store.views.rules.list_rule_candidates(status=status)
    else:
        candidates = list(reversed(evaluation.load_rule_candidates()))
    if status != "all":
        candidates = [item for item in candidates if str(item.get("status", "open")) == status]
    if limit is None:
        return candidates
    return candidates[max(0, offset):max(0, offset) + max(1, limit)]


def load_rule_candidates_page(
    store: Any,
    status: str = "all",
    *,
    limit: int,
    cursor: str | None = None,
) -> dict[str, Any]:
    if hasattr(store.views.rules, "list_rule_candidates_page"):
        return store.views.rules.list_rule_candidates_page(status, limit=limit, cursor=cursor)
    if hasattr(store.views.rules, "list_rule_candidates"):
        try:
            candidates = store.views.rules.list_rule_candidates(status=status)
        except TypeError:
            candidates = store.views.rules.list_rule_candidates(status)
    else:
        candidates = list(reversed(evaluation.load_rule_candidates()))
    if status != "all":
        candidates = [item for item in candidates if str(item.get("status", "open")) == status]
    return paginate_items(
        candidates,
        limit=limit,
        cursor=cursor,
        id_key="candidate_id",
        descending=True,
    )


def transition_candidate(
    candidate_id: str,
    expected_status: str,
    new_status: str,
    store: Any,
) -> dict[str, Any]:
    if hasattr(store.views.rules, "transition_rule_candidate"):
        candidate = store.views.rules.transition_rule_candidate(candidate_id, expected_status, new_status)
        if candidate is not None:
            return candidate
        existing = next(
            (
                item
                for item in load_rule_candidates(store, status="all")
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


def transition_candidate_or_http(
    candidate_id: str,
    expected_status: str,
    new_status: str,
    store: Any,
) -> RuleCandidateItem:
    try:
        candidate = transition_candidate(candidate_id, expected_status, new_status, store)
    except evaluation.EvaluationRecordNotFound as exc:
        raise HTTPException(status_code=404, detail="规则候选不存在") from exc
    except evaluation.EvaluationStateConflict as exc:
        raise HTTPException(status_code=400, detail="规则候选已处理") from exc
    return RuleCandidateItem.model_validate(candidate)


def manual_sample_provenance(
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


def apply_real_sample_update(
    item: RealSampleItem,
    body: RealSampleUpdate,
    actor_context: ActorContext,
) -> RealSampleItem:
    content_or_labels_changed = False
    if body.name is not None:
        item.name = dlp.redact_text(body.name.strip()) or "未命名真实样本"
    if body.source_label is not None:
        item.source_label = dlp.redact_text(body.source_label.strip()) or "manual"
    if (
        body.review_perspective is not None
        and body.review_perspective != item.review_perspective
    ):
        item.review_perspective = body.review_perspective
        content_or_labels_changed = True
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
    overlap = overlapping_rule_ids(item.expected_rule_ids, item.must_not_hit)
    if overlap:
        raise HTTPException(
            status_code=400,
            detail="同一规则不能同时标记为期望命中和禁止命中: " + ", ".join(overlap),
        )
    if content_or_labels_changed:
        item.split = "quarantine"
        item.label_provenance = manual_sample_provenance(
            redacted_text=item.redacted_text,
            expected_rule_ids=item.expected_rule_ids,
            must_not_hit=item.must_not_hit,
            labeled_by=actor_context.actor_id,
            labeled_at=datetime.now(timezone.utc).isoformat(),
        )
    return RealSampleItem.model_validate(item.model_dump())

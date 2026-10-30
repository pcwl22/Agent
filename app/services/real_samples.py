"""Application workflows for governed real-sample writes."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Protocol

from app.ports.review import RuleEngineOwner
from app.ports.views import StoreWithViews
from app import evaluation
from app.services.store_access import audit, audit_record
from app.auth import ActorContext
from app.pagination import paginate_items
from app.schemas import (
    CursorPage,
    EvaluationSummary,
    RealSampleCreate,
    RealSampleItem,
    RealSampleLabelProvenance,
    RealSampleUpdate,
    RealSampleVerifyRequest,
)
from app.services import dlp
from app.services.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.services.real_sample_labels import (
    normalize_rule_ids,
    overlapping_rule_ids,
    real_sample_label_fingerprint,
)


def _load_samples(store: StoreWithViews) -> list[dict[str, Any]]:
    if hasattr(store.views.samples, "list_real_samples"):
        try:
            return store.views.samples.list_real_samples(limit=None, offset=0, include_holdout=True)
        except TypeError:
            return store.views.samples.list_real_samples()
    return evaluation.load_real_samples()


def _is_verified_gate_sample(item: RealSampleItem) -> bool:
    return item.split in {"validation", "holdout"} and item.label_provenance.status == "verified"


def _can_manage_verified_samples(actor: ActorContext) -> bool:
    return (
        not actor.roles.isdisjoint({"evaluation_curator", "system_admin"})
        and ("evaluation:verify" in actor.scopes or "*" in actor.scopes)
    )


def list_samples(
    store: StoreWithViews, *, limit: int, cursor: str | None, include_holdout: bool
) -> CursorPage[RealSampleItem]:
    """Return a visibility-filtered cursor page of governed samples."""
    if hasattr(store.views.samples, "list_real_samples_page"):
        page = store.views.samples.list_real_samples_page(
            limit=limit, cursor=cursor, include_holdout=include_holdout
        )
    else:
        samples = _load_samples(store)
        if not include_holdout:
            samples = [item for item in samples if item.get("split") != "holdout"]
        page = paginate_items(
            samples, limit=limit, cursor=cursor,
            id_key="sample_id", descending=False,
        )
    return CursorPage[RealSampleItem](
        items=[RealSampleItem.model_validate(item) for item in page["items"]],
        next_cursor=page["next_cursor"],
        has_more=page["has_more"],
    )


class ValidationSummarizer(Protocol):
    def __call__(
        self, cases: list[dict[str, Any]], *, trend: list[dict[str, Any]],
        agent: RuleEngineOwner,
    ) -> EvaluationSummary: ...


def build_validation_summary(
    store: StoreWithViews,
    agent: RuleEngineOwner,
    *,
    summarize: ValidationSummarizer = evaluation.build_summary_from_cases,
) -> EvaluationSummary:
    """Evaluate only independently verified validation samples."""
    eligible: list[dict[str, Any]] = []
    for raw in _load_samples(store):
        sample = RealSampleItem.model_validate(raw)
        provenance = sample.label_provenance
        if (
            sample.split == "validation"
            and provenance.status == "verified"
            and provenance.policy == "complete"
            and provenance.derived_from_prediction is False
        ):
            eligible.append(sample.model_dump())
    return summarize(eligible, trend=[], agent=agent)


def _manual_provenance(
    *, redacted_text: str, expected_rule_ids: list[str], must_not_hit: list[str],
    labeled_by: str, labeled_at: str,
) -> RealSampleLabelProvenance:
    has_labels = bool(expected_rule_ids or must_not_hit)
    return RealSampleLabelProvenance(
        policy="partial" if has_labels else "unlabeled",
        status="provisional" if has_labels else "unlabeled",
        source="manual",
        derived_from_prediction=False,
        label_fingerprint=real_sample_label_fingerprint(
            redacted_text, expected_rule_ids, must_not_hit
        ),
        labeled_by=labeled_by,
        labeled_at=labeled_at,
    )


def create_sample(body: RealSampleCreate, actor: ActorContext, store: StoreWithViews) -> RealSampleItem:
    """Protect, label, audit and persist a quarantined sample."""
    if not body.text.strip():
        raise ValidationError("样本文本为空")
    protected = dlp.protect_examples([body.text])
    if not protected.examples:
        raise ValidationError("样本文本为空")
    labeled_at = datetime.now(timezone.utc).isoformat()
    sample = RealSampleItem(
        sample_id=f"real-{uuid.uuid4().hex[:10]}",
        name=dlp.redact_text(body.name.strip()) or "未命名真实样本",
        source_label=dlp.redact_text(body.source_label.strip()) or "manual",
        review_perspective=body.review_perspective,
        redacted_text=protected.examples[0],
        expected_rule_ids=body.expected_rule_ids,
        must_not_hit=body.must_not_hit,
        example_fingerprints=protected.fingerprints,
        source_refs=protected.source_refs,
        split="quarantine",
        label_provenance=_manual_provenance(
            redacted_text=protected.examples[0],
            expected_rule_ids=body.expected_rule_ids,
            must_not_hit=body.must_not_hit,
            labeled_by=actor.actor_id,
            labeled_at=labeled_at,
        ),
        created_at=labeled_at,
    )
    audit_entry = audit_record(
        "evaluation.real_sample.create", "real_sample", sample.sample_id,
        {"name": sample.name, "source_label": sample.source_label}, actor=actor,
    )
    atomic_create = (
        store.views.samples.create_real_sample_with_audit
        if callable(getattr(store.views.samples, "create_real_sample_with_audit", None))
        else None
    )
    if callable(atomic_create):
        sample = RealSampleItem.model_validate(
            atomic_create(sample.model_dump(), audit_entry)
        )
    elif hasattr(store.views.samples, "create_real_sample"):
        store.views.samples.create_real_sample(sample.model_dump())
    else:
        evaluation.mutate_real_samples(lambda samples: samples.append(sample.model_dump()))
    if not callable(atomic_create):
        audit(
            "evaluation.real_sample.create", "real_sample", sample.sample_id,
            {"name": sample.name, "source_label": sample.source_label},
            store=store, actor=actor,
        )
    return sample


def _apply_update(
    item: RealSampleItem, body: RealSampleUpdate, actor: ActorContext
) -> RealSampleItem:
    content_or_labels_changed = False
    if body.name is not None:
        item.name = dlp.redact_text(body.name.strip()) or "未命名真实样本"
    if body.source_label is not None:
        item.source_label = dlp.redact_text(body.source_label.strip()) or "manual"
    if body.review_perspective is not None and body.review_perspective != item.review_perspective:
        item.review_perspective = body.review_perspective
        content_or_labels_changed = True
    if body.text is not None:
        if not body.text.strip():
            raise ValidationError("样本文本为空")
        protected = dlp.protect_examples([body.text])
        if not protected.examples:
            raise ValidationError("样本文本为空")
        if dlp.fingerprint_text(protected.examples[0]) != dlp.fingerprint_text(item.redacted_text):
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
        raise ValidationError(
            "同一规则不能同时标记为期望命中和禁止命中: " + ", ".join(overlap)
        )
    if content_or_labels_changed:
        item.split = "quarantine"
        item.label_provenance = _manual_provenance(
            redacted_text=item.redacted_text,
            expected_rule_ids=item.expected_rule_ids,
            must_not_hit=item.must_not_hit,
            labeled_by=actor.actor_id,
            labeled_at=datetime.now(timezone.utc).isoformat(),
        )
    return RealSampleItem.model_validate(item.model_dump())


def update_sample(
    sample_id: str, body: RealSampleUpdate, actor: ActorContext, store: StoreWithViews
) -> RealSampleItem:
    """Update sample metadata or governed labels with CAS protection."""
    def mutate(samples: list[dict[str, Any]]) -> RealSampleItem:
        for index, sample in enumerate(samples):
            if str(sample.get("sample_id")) != sample_id:
                continue
            item = _apply_update(RealSampleItem.model_validate(sample), body, actor)
            samples[index] = item.model_dump()
            return item
        raise NotFoundError("真实样本不存在")

    if hasattr(store.views.samples, "update_real_sample"):
        current = next(
            (item for item in _load_samples(store) if str(item.get("sample_id")) == sample_id),
            None,
        )
        if current is None:
            raise NotFoundError("真实样本不存在")
        item = RealSampleItem.model_validate(current)
        if _is_verified_gate_sample(item) and not _can_manage_verified_samples(actor):
            raise ForbiddenError("已验证评估样本只能由评估策展人或系统管理员修改")
        expected_fingerprint = item.label_provenance.label_fingerprint
        expected_perspective = item.review_perspective
        expected_split = item.split
        expected_label_status = item.label_provenance.status
        item = _apply_update(item, body, actor)
        governed_changed = (
            item.label_provenance.label_fingerprint != expected_fingerprint
            or item.review_perspective != expected_perspective
        )
        updates: dict[str, Any] = {}
        if body.name is not None:
            updates["name"] = item.name
        if body.source_label is not None:
            updates["source_label"] = item.source_label
        if governed_changed:
            updates.update({
                "redacted_text": item.redacted_text,
                "expected_rule_ids": item.expected_rule_ids,
                "must_not_hit": item.must_not_hit,
                "example_fingerprints": item.example_fingerprints,
                "review_perspective": item.review_perspective.value,
                "split": item.split,
                "label_provenance": item.label_provenance.model_dump(),
            })
        audit_entry = audit_record(
            "evaluation.real_sample.update", "real_sample", sample_id,
            {"name": item.name, "source_label": item.source_label}, actor=actor,
        )
        atomic_update = (
            store.views.samples.update_real_sample_with_audit
            if callable(getattr(store.views.samples, "update_real_sample_with_audit", None))
            else None
        )
        if callable(atomic_update):
            persisted = atomic_update(
                sample_id, updates, audit_entry,
                expected_label_fingerprint=expected_fingerprint,
                expected_review_perspective=expected_perspective.value,
                expected_split=expected_split,
                expected_label_status=expected_label_status,
            )
        elif governed_changed and hasattr(store.views.samples, "update_real_sample_if_label_fingerprint"):
            persisted = store.views.samples.update_real_sample_if_label_fingerprint(
                sample_id, expected_fingerprint, updates
            )
        else:
            persisted = store.views.samples.update_real_sample(sample_id, updates)
        if persisted is None:
            raise ConflictError("样本已被其他主体修改，请刷新后重试")
        item = RealSampleItem.model_validate(persisted)
    else:
        item = evaluation.mutate_real_samples(mutate)
        atomic_update = None
    if not callable(atomic_update):
        audit(
            "evaluation.real_sample.update", "real_sample", sample_id,
            {"name": item.name, "source_label": item.source_label},
            store=store, actor=actor,
        )
    return item


def delete_sample(sample_id: str, actor: ActorContext, store: StoreWithViews) -> dict[str, str]:
    """Delete one sample and append its audit record atomically when possible."""
    def mutate(samples: list[dict[str, Any]]) -> None:
        for index, sample in enumerate(samples):
            if str(sample.get("sample_id")) == sample_id:
                samples.pop(index)
                return
        raise NotFoundError("真实样本不存在")

    current = next(
        (item for item in _load_samples(store) if str(item.get("sample_id")) == sample_id),
        None,
    )
    if current is None:
        raise NotFoundError("真实样本不存在")
    current_item = RealSampleItem.model_validate(current)
    if _is_verified_gate_sample(current_item) and not _can_manage_verified_samples(actor):
        raise ForbiddenError("已验证评估样本只能由评估策展人或系统管理员删除")
    audit_entry = audit_record(
        "evaluation.real_sample.delete", "real_sample", sample_id,
        {"sample_id": sample_id}, actor=actor,
    )
    atomic_delete = (
        store.views.samples.delete_real_sample_with_audit
        if callable(getattr(store.views.samples, "delete_real_sample_with_audit", None))
        else None
    )
    if callable(atomic_delete):
        if not atomic_delete(
            sample_id,
            audit_entry,
            expected_label_fingerprint=current_item.label_provenance.label_fingerprint,
            expected_review_perspective=current_item.review_perspective.value,
            expected_split=current_item.split,
            expected_label_status=current_item.label_provenance.status,
        ):
            raise ConflictError("样本已被其他主体修改，请刷新后重试")
    elif hasattr(store.views.samples, "delete_real_sample"):
        if not store.views.samples.delete_real_sample(sample_id):
            raise NotFoundError("真实样本不存在")
    else:
        evaluation.mutate_real_samples(mutate)
    if not callable(atomic_delete):
        audit(
            "evaluation.real_sample.delete", "real_sample", sample_id,
            {"sample_id": sample_id}, store=store, actor=actor,
        )
    return {"status": "deleted"}


def verify_sample(
    sample_id: str,
    body: RealSampleVerifyRequest,
    actor: ActorContext,
    store: StoreWithViews,
) -> RealSampleItem:
    """Apply maker-checker verification and persist it with CAS semantics."""
    current = next(
        (item for item in _load_samples(store) if str(item.get("sample_id")) == sample_id),
        None,
    )
    if current is None:
        raise NotFoundError("真实样本不存在")
    item = RealSampleItem.model_validate(current)
    if item.label_provenance.derived_from_prediction is not False:
        raise ConflictError("prediction-derived 或未知来源标签不能验证")
    if not item.expected_rule_ids and not item.must_not_hit:
        raise ConflictError("无标签样本不能验证")
    if body.expected_label_fingerprint != item.label_provenance.label_fingerprint:
        raise ConflictError("标签已变化，请刷新样本后重新验证")
    if body.expected_review_perspective != item.review_perspective:
        raise ConflictError("审查视角已变化，请刷新样本后重新验证")
    if not item.label_provenance.labeled_by or not item.label_provenance.labeled_at:
        raise ConflictError("缺少可验证的独立标注主体")
    if actor.actor_id == item.label_provenance.labeled_by:
        raise ConflictError("标注者不能验证自己的标签")

    expected_split = item.split
    item.split = body.split
    item.label_provenance = RealSampleLabelProvenance(
        policy="complete",
        status="verified",
        source=item.label_provenance.source,
        derived_from_prediction=False,
        label_fingerprint=item.label_provenance.label_fingerprint,
        labeled_by=item.label_provenance.labeled_by,
        labeled_at=item.label_provenance.labeled_at,
        verified_by=actor.actor_id,
        verified_at=datetime.now(timezone.utc).isoformat(),
    )
    updates = {"split": item.split, "label_provenance": item.label_provenance.model_dump()}
    audit_entry = audit_record(
        "evaluation.real_sample.verify", "real_sample", sample_id,
        {"split": item.split, "label_policy": item.label_provenance.policy}, actor=actor,
    )
    atomic_update = (
        store.views.samples.update_real_sample_with_audit
        if callable(getattr(store.views.samples, "update_real_sample_with_audit", None))
        else None
    )
    if callable(atomic_update):
        persisted = atomic_update(
            sample_id, updates, audit_entry,
            expected_label_fingerprint=body.expected_label_fingerprint,
            expected_review_perspective=body.expected_review_perspective.value,
            expected_split=expected_split,
            expected_label_status="provisional",
        )
        if persisted is None:
            raise ConflictError("标签已变化，请刷新样本后重新验证")
        item = RealSampleItem.model_validate(persisted)
    elif hasattr(store.views.samples, "update_real_sample_if_label_fingerprint"):
        persisted = store.views.samples.update_real_sample_if_label_fingerprint(
            sample_id, body.expected_label_fingerprint, updates
        )
        if persisted is None:
            raise ConflictError("标签已变化，请刷新样本后重新验证")
        item = RealSampleItem.model_validate(persisted)
    elif hasattr(store.views.samples, "update_real_sample"):
        persisted = store.views.samples.update_real_sample(sample_id, updates)
        if persisted is None:
            raise NotFoundError("真实样本不存在")
        item = RealSampleItem.model_validate(persisted)
    else:
        def mutate(samples: list[dict[str, Any]]) -> RealSampleItem:
            for index, sample in enumerate(samples):
                if str(sample.get("sample_id")) == sample_id:
                    samples[index] = item.model_dump()
                    return item
            raise NotFoundError("真实样本不存在")

        item = evaluation.mutate_real_samples(mutate)
    if not callable(atomic_update):
        audit(
            "evaluation.real_sample.verify", "real_sample", sample_id,
            {"split": item.split, "label_policy": item.label_provenance.policy},
            store=store, actor=actor,
        )
    return item

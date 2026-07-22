"""Governed real-sample CRUD and verification routes."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app import evaluation
from app.api_helpers import audit, audit_record
from app.auth import ActorContext, require_api_key, require_roles, require_scopes
from app.dependencies import get_tenant_agent, get_tenant_store
from app.postgres_store import AuditWriteError
from app.routers.evaluation_support import (
    apply_real_sample_update,
    eligible_verified_real_samples,
    load_real_samples,
    load_real_samples_page,
    manual_sample_provenance,
)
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

router = APIRouter()


@router.post(
    "/evaluation/real-samples",
    response_model=RealSampleItem,
    dependencies=[Depends(require_scopes("evaluation:write"))],
)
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
        review_perspective=body.review_perspective,
        redacted_text=protected.examples[0],
        expected_rule_ids=body.expected_rule_ids,
        must_not_hit=body.must_not_hit,
        example_fingerprints=protected.fingerprints,
        source_refs=protected.source_refs,
        split="quarantine",
        label_provenance=manual_sample_provenance(
            redacted_text=protected.examples[0],
            expected_rule_ids=body.expected_rule_ids,
            must_not_hit=body.must_not_hit,
            labeled_by=actor_context.actor_id,
            labeled_at=labeled_at,
        ),
        created_at=labeled_at,
    )
    audit_entry = audit_record(
        "evaluation.real_sample.create",
        "real_sample",
        sample.sample_id,
        {"name": sample.name, "source_label": sample.source_label},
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
            "evaluation.real_sample.create",
            "real_sample",
            sample.sample_id,
            {"name": sample.name, "source_label": sample.source_label},
            store=store,
            actor=actor_context,
        )
    return sample


@router.patch(
    "/evaluation/real-samples/{sample_id}",
    response_model=RealSampleItem,
    dependencies=[Depends(require_scopes("evaluation:write"))],
)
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
            item = apply_real_sample_update(
                RealSampleItem.model_validate(sample), body, actor_context
            )
            samples[index] = item.model_dump()
            return item
        raise HTTPException(status_code=404, detail="真实样本不存在")

    if hasattr(store, "update_real_sample"):
        current = next(
            (item for item in load_real_samples(store) if str(item.get("sample_id")) == sample_id),
            None,
        )
        if current is None:
            raise HTTPException(status_code=404, detail="真实样本不存在")
        item = RealSampleItem.model_validate(current)
        expected_label_fingerprint = item.label_provenance.label_fingerprint
        expected_review_perspective = item.review_perspective
        item = apply_real_sample_update(item, body, actor_context)
        governed_label_changed = (
            item.label_provenance.label_fingerprint != expected_label_fingerprint
            or item.review_perspective != expected_review_perspective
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
                    "review_perspective": item.review_perspective.value,
                    "split": item.split,
                    "label_provenance": item.label_provenance.model_dump(),
                }
            )
        audit_entry = audit_record(
            "evaluation.real_sample.update",
            "real_sample",
            sample_id,
            {"name": item.name, "source_label": item.source_label},
            actor=actor_context,
        )
        atomic_update = getattr(store, "update_real_sample_with_audit", None)
        if callable(atomic_update):
            try:
                persisted = atomic_update(
                    sample_id,
                    updates,
                    audit_entry,
                    expected_label_fingerprint=(
                        expected_label_fingerprint if governed_label_changed else None
                    ),
                )
            except AuditWriteError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
        elif governed_label_changed and hasattr(
            store, "update_real_sample_if_label_fingerprint"
        ):
            persisted = store.update_real_sample_if_label_fingerprint(
                sample_id, expected_label_fingerprint, updates
            )
            if persisted is None:
                raise HTTPException(status_code=409, detail="样本已被其他主体修改，请刷新后重试")
        else:
            persisted = store.update_real_sample(sample_id, updates)
        if persisted is None:
            if governed_label_changed:
                raise HTTPException(status_code=409, detail="样本已被其他主体修改，请刷新后重试")
            raise HTTPException(status_code=404, detail="真实样本不存在")
        item = RealSampleItem.model_validate(persisted)
    else:
        item = evaluation.mutate_real_samples(mutate)
    if not callable(getattr(store, "update_real_sample_with_audit", None)):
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
        (item for item in load_real_samples(store) if str(item.get("sample_id")) == sample_id),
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
    if body.expected_review_perspective != item.review_perspective:
        raise HTTPException(status_code=409, detail="审查视角已变化，请刷新样本后重新验证")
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
    updates = {
        "split": item.split,
        "label_provenance": item.label_provenance.model_dump(),
    }
    audit_entry = audit_record(
        "evaluation.real_sample.verify",
        "real_sample",
        sample_id,
        {"split": item.split, "label_policy": item.label_provenance.policy},
        actor=actor_context,
    )
    atomic_update = getattr(store, "update_real_sample_with_audit", None)
    if callable(atomic_update):
        try:
            persisted = atomic_update(
                sample_id,
                updates,
                audit_entry,
                expected_label_fingerprint=body.expected_label_fingerprint,
            )
        except AuditWriteError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if persisted is None:
            raise HTTPException(status_code=409, detail="标签已变化，请刷新样本后重新验证")
        item = RealSampleItem.model_validate(persisted)
    elif hasattr(store, "update_real_sample_if_label_fingerprint"):
        persisted = store.update_real_sample_if_label_fingerprint(
            sample_id, body.expected_label_fingerprint, updates
        )
        if persisted is None:
            raise HTTPException(status_code=409, detail="标签已变化，请刷新样本后重新验证")
        item = RealSampleItem.model_validate(persisted)
    elif hasattr(store, "update_real_sample"):
        persisted = store.update_real_sample(sample_id, updates)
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
    if not callable(atomic_update):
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
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> dict[str, str]:
    """删除一条真实合同脱敏评估样本。"""

    def mutate(samples: list[dict[str, Any]]) -> None:
        for index, sample in enumerate(samples):
            if str(sample.get("sample_id")) == sample_id:
                samples.pop(index)
                return
        raise HTTPException(status_code=404, detail="真实样本不存在")

    audit_entry = audit_record(
        "evaluation.real_sample.delete",
        "real_sample",
        sample_id,
        {"sample_id": sample_id},
        actor=actor_context,
    )
    atomic_delete = getattr(store, "delete_real_sample_with_audit", None)
    if callable(atomic_delete):
        try:
            deleted = atomic_delete(sample_id, audit_entry)
        except AuditWriteError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="真实样本不存在")
    elif hasattr(store, "delete_real_sample"):
        if not store.delete_real_sample(sample_id):
            raise HTTPException(status_code=404, detail="真实样本不存在")
    else:
        evaluation.mutate_real_samples(mutate)
    if not callable(atomic_delete):
        audit(
            "evaluation.real_sample.delete",
            "real_sample",
            sample_id,
            {"sample_id": sample_id},
            store=store,
            actor=actor_context,
        )
    return {"status": "deleted"}


@router.get(
    "/evaluation/real-samples",
    response_model=CursorPage[RealSampleItem],
    dependencies=[Depends(require_scopes("evaluation:read"))],
)
def list_real_samples(
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    actor_context: ActorContext = Depends(require_api_key),
    store: Any = Depends(get_tenant_store),
) -> CursorPage[RealSampleItem]:
    """列出已登记的真实合同脱敏样本。"""
    include_holdout = not actor_context.roles.isdisjoint({"evaluation_curator", "system_admin"})
    try:
        page = load_real_samples_page(
            store,
            limit=limit,
            cursor=cursor,
            include_holdout=include_holdout,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CursorPage[RealSampleItem](
        items=[RealSampleItem.model_validate(item) for item in page["items"]],
        next_cursor=page["next_cursor"],
        has_more=page["has_more"],
    )


@router.get(
    "/evaluation/real-samples/summary",
    response_model=EvaluationSummary,
    dependencies=[Depends(require_scopes("evaluation:read"))],
)
def real_samples_summary(
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> EvaluationSummary:
    """对真实合同脱敏样本运行规则评估。"""
    samples = eligible_verified_real_samples(
        load_real_samples(store),
        allowed_splits=frozenset({"validation"}),
    )
    return evaluation.build_summary_from_cases(samples, trend=[], agent=agent)

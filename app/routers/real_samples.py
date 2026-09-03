"""Governed real-sample CRUD and verification routes."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app import evaluation
from app.auth import ActorContext, require_api_key, require_roles, require_scopes
from app.dependencies import get_tenant_agent, get_tenant_store
from app.postgres_store import AuditWriteError
from app.schemas import (
    CursorPage,
    EvaluationSummary,
    RealSampleCreate,
    RealSampleItem,
    RealSampleUpdate,
    RealSampleVerifyRequest,
)
from app.services import real_samples as real_sample_service
from app.services.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError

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
    try:
        return real_sample_service.create_sample(body, actor_context, store)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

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
    try:
        return real_sample_service.update_sample(sample_id, body, actor_context, store)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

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
    try:
        return real_sample_service.verify_sample(sample_id, body, actor_context, store)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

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
    try:
        return real_sample_service.delete_sample(sample_id, actor_context, store)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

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
        return real_sample_service.list_samples(
            store, limit=limit, cursor=cursor, include_holdout=include_holdout
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
    return real_sample_service.build_validation_summary(
        store, agent, summarize=evaluation.build_summary_from_cases
    )

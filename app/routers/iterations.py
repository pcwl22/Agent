"""Governed autonomous-iteration control-plane routes."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.services.store_access import audit, audit_record
from app.auth import ActorContext, require_api_key, require_roles, require_scopes
from app.dependencies import get_tenant_agent, get_tenant_store
from app.ports.errors import AuditWriteError
from app.ports.views import view_for
from app.schemas import (
    CanaryCreateRequest,
    IterationApprovalRequest,
    IterationAutonomousCycleRequest,
    IterationCreateRequest,
    IterationRollbackRequest,
)
from app.services import canary as canary_service
from app.services import iterations as iteration_service

router = APIRouter(dependencies=[Depends(require_api_key)])


@router.post(
    "/iterations/{iteration_id}/canary",
    dependencies=[Depends(require_scopes("iteration:deploy"))],
)
def create_canary_deployment(
    iteration_id: str,
    body: CanaryCreateRequest,
    actor_context: ActorContext = Depends(require_roles("release_manager", "system_admin")),
    store: Any = Depends(get_tenant_store),
) -> dict:
    try:
        deployment = canary_service.create_canary_deployment(
            iteration_id,
            traffic_percent=body.traffic_percent,
            min_observations=body.min_observations,
            max_regression_rate=body.max_regression_rate,
            max_latency_increase_ms=body.max_latency_increase_ms,
            actor=actor_context.actor_id,
            store=store,
            audit_actor=actor_context,
        )
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except canary_service.CanaryError as exc:
        status_code = 503 if "PostgreSQL" in str(exc) else 409
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    return canary_service.public_deployment(deployment)


@router.get(
    "/canary-deployments",
    dependencies=[Depends(require_scopes("iteration:read"))],
)
def list_canary_deployments(
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    store: Any = Depends(get_tenant_store),
) -> list[dict]:
    if not hasattr(store.views.canary, "list_canary_deployments"):
        raise HTTPException(status_code=503, detail="Canary 需要 PostgreSQL 控制平面")
    return [
        canary_service.public_deployment(item)
        for item in store.views.canary.list_canary_deployments(limit=limit)
    ]


@router.get(
    "/canary-deployments/{deployment_id}",
    dependencies=[Depends(require_scopes("iteration:read"))],
)
def get_canary_deployment(
    deployment_id: str,
    store: Any = Depends(get_tenant_store),
) -> dict:
    if not hasattr(store.views.canary, "get_canary_deployment"):
        raise HTTPException(status_code=503, detail="Canary 需要 PostgreSQL 控制平面")
    deployment = store.views.canary.get_canary_deployment(deployment_id)
    if deployment is None:
        raise HTTPException(status_code=404, detail="Canary deployment 不存在")
    result = canary_service.public_deployment(deployment)
    result["observations"] = store.views.canary.list_shadow_observations(deployment_id, limit=100)
    return result


@router.post(
    "/iterations/autonomous-cycle",
    dependencies=[Depends(require_scopes("iteration:evaluate"))],
)
def autonomous_cycle(
    body: IterationAutonomousCycleRequest,
    actor_context: ActorContext = Depends(require_roles("automation", "system_admin")),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> dict:
    try:
        result = iteration_service.run_autonomous_cycle(
            mode=body.mode,
            max_candidates=body.max_candidates,
            policy=body.policy.model_dump() if body.policy else None,
            agent=agent,
            store=store,
            proposer_actor=actor_context.actor_id,
        )
    except iteration_service.IterationError as exc:
        status_code = 503 if "PostgreSQL" in str(exc) else 409
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    audit(
        "iteration.autonomous_cycle",
        "iteration_cycle",
        "autonomous",
        {
            "mode": body.mode,
            "created": result["created"],
            "reused": result["reused"],
            "skipped": result["skipped"],
        },
        store=store,
        actor=actor_context,
    )
    return result


@router.post(
    "/iterations",
    dependencies=[Depends(require_scopes("iteration:evaluate"))],
)
def create_iteration(
    body: IterationCreateRequest,
    actor_context: ActorContext = Depends(
        require_roles("rule_proposer", "automation", "system_admin")
    ),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> dict:
    _require_control_plane(store, "create_iteration_run")
    creation_audit = audit_record(
        "iteration.create",
        "iteration",
        "pending",
        {"candidate_id": body.candidate_id, "mode": body.mode},
        actor=actor_context,
    )
    try:
        run = iteration_service.start_iteration(
            body.candidate_id,
            mode=body.mode,
            policy=body.policy.model_dump() if body.policy else None,
            proposer_actor=actor_context.actor_id,
            agent=agent,
            store=store,
            creation_audit=creation_audit,
        )
    except iteration_service.IterationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuditWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not hasattr(store.views.iterations, "create_iteration_run_with_event_and_audit"):
        audit(
            "iteration.create",
            "iteration",
            run["iteration_id"],
            {"candidate_id": body.candidate_id, "mode": body.mode, "status": run["status"]},
            store=store,
            actor=actor_context,
        )
    return iteration_service.public_iteration(run)


@router.get(
    "/iterations",
    dependencies=[Depends(require_scopes("iteration:read"))],
)
def list_iterations(
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    store: Any = Depends(get_tenant_store),
) -> list[dict]:
    if not hasattr(store.views.iterations, "list_iteration_runs"):
        raise HTTPException(status_code=503, detail="自主迭代需要 PostgreSQL 控制平面")
    return [
        iteration_service.public_iteration(item)
        for item in store.views.iterations.list_iteration_runs(limit=limit)
    ]


@router.get(
    "/iterations/{iteration_id}",
    dependencies=[Depends(require_scopes("iteration:read"))],
)
def get_iteration(
    iteration_id: str,
    store: Any = Depends(get_tenant_store),
) -> dict:
    if not hasattr(store.views.iterations, "get_iteration_run"):
        raise HTTPException(status_code=503, detail="自主迭代需要 PostgreSQL 控制平面")
    run = store.views.iterations.get_iteration_run(iteration_id)
    if run is None:
        raise HTTPException(status_code=404, detail="迭代不存在")
    result = iteration_service.public_iteration(run)
    result["events"] = store.views.iterations.list_iteration_events(iteration_id)
    if hasattr(store.views.iterations, "list_iteration_approvals"):
        result["approvals"] = store.views.iterations.list_iteration_approvals(iteration_id)
    return result


@router.delete(
    "/iterations/{iteration_id}",
    dependencies=[Depends(require_scopes("iteration:delete"))],
)
def delete_iteration(
    iteration_id: str,
    actor_context: ActorContext = Depends(require_roles("system_admin")),
    store: Any = Depends(get_tenant_store),
) -> dict:
    try:
        deleted = iteration_service.delete_iteration_run(
            iteration_id,
            store=store,
            actor=actor_context,
        )
    except AuditWriteError as exc:
        raise HTTPException(
            status_code=503,
            detail="关键审计日志写入失败，删除操作已回滚",
        ) from exc
    except iteration_service.IterationError as exc:
        status_code = 503 if "PostgreSQL" in str(exc) else 409
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    if deleted is None:
        raise HTTPException(status_code=404, detail="迭代不存在")
    return {"deleted": True, "iteration_id": iteration_id}


@router.post(
    "/iterations/{iteration_id}/approve",
    dependencies=[Depends(require_scopes("iteration:approve"))],
)
def approve_iteration(
    iteration_id: str,
    body: IterationApprovalRequest,
    actor_context: ActorContext = Depends(require_roles("rule_approver", "system_admin")),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> dict:
    _require_control_plane(store, "promote_iteration_and_candidate")
    claimed_actor = body.actor.strip()
    if not claimed_actor:
        raise HTTPException(status_code=400, detail="审批人不能为空")
    try:
        run = iteration_service.approve_iteration(
            iteration_id,
            actor=actor_context.actor_id,
            credential_id=actor_context.credential_id,
            audit_detail=_actor_audit_detail(
                actor_context,
                claimed_actor=claimed_actor,
            ),
            agent=agent,
            store=store,
        )
    except AuditWriteError as exc:
        raise HTTPException(
            status_code=503,
            detail="关键审计日志写入失败，状态变更已回滚",
        ) from exc
    except iteration_service.IterationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return iteration_service.public_iteration(run)


@router.post(
    "/iterations/{iteration_id}/rollback",
    dependencies=[Depends(require_scopes("iteration:rollback"))],
)
def rollback_iteration(
    iteration_id: str,
    body: IterationRollbackRequest,
    actor_context: ActorContext = Depends(require_roles("release_manager", "system_admin")),
    agent: Any = Depends(get_tenant_agent),
    store: Any = Depends(get_tenant_store),
) -> dict:
    _require_control_plane(store, "rollback_iteration_run")
    claimed_actor = body.actor.strip()
    reason = body.reason.strip()
    if not claimed_actor or not reason:
        raise HTTPException(status_code=400, detail="回滚人和原因不能为空")
    try:
        run = iteration_service.rollback_iteration(
            iteration_id,
            actor=actor_context.actor_id,
            credential_id=actor_context.credential_id,
            audit_detail=_actor_audit_detail(
                actor_context,
                claimed_actor=claimed_actor,
            ),
            reason=reason,
            agent=agent,
            store=store,
        )
    except AuditWriteError as exc:
        raise HTTPException(
            status_code=503,
            detail="关键审计日志写入失败，状态变更已回滚",
        ) from exc
    except iteration_service.IterationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return iteration_service.public_iteration(run)


def _require_control_plane(store: Any, method: str) -> None:
    view = view_for(store, method)
    if view is None or not hasattr(view, method):
        raise HTTPException(status_code=503, detail="自主迭代需要 PostgreSQL 控制平面")


def _actor_audit_detail(
    actor: ActorContext,
    *,
    claimed_actor: str,
) -> dict[str, Any]:
    return {
        "claimed_actor": claimed_actor,
        "actor_id": actor.actor_id,
        "actor_roles": sorted(actor.roles),
        "actor_scopes": sorted(actor.scopes),
        "actor_auth_method": actor.auth_method,
        "tenant_id": actor.tenant_id,
        "credential_id": actor.credential_id,
    }

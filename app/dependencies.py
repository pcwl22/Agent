"""FastAPI tenant dependencies over the shared runtime resource factories.

Public factory re-exports preserve dependency_overrides identity and the existing
HTTP imports. Process-local state lives only in app.runtime.
"""
from __future__ import annotations

from typing import Any
from fastapi import Depends, HTTPException
from app.agent import ContractReviewAgent
from app.auth import ActorContext, get_actor_context
from app.services.exceptions import TenantNotProvisionedError
from app.runtime import (
    get_settings as get_settings,
    get_store as get_store,
    close_store as close_store,
    get_agent as get_agent,
    get_agent_for_tenant as get_agent_for_tenant,
    set_store_override as set_store_override,
    set_agent_override as set_agent_override,
    reset_overrides as reset_overrides,
)


def get_tenant_store(
    actor: ActorContext = Depends(get_actor_context),
    root: Any = Depends(get_store),
) -> Any:
    """Bind a capable root store to the authenticated actor's tenant.

    PostgreSQL exposes ``for_tenant`` and receives no tenant value from request
    payloads or headers. Local stores are single-tenant only and fail closed for
    every non-default tenant because their files/memory are not tenant-qualified.
    """
    tenant_id = _authenticated_tenant_id(actor)
    for_tenant = getattr(root, "for_tenant", None)
    if callable(for_tenant):
        try:
            return for_tenant(tenant_id)
        except TenantNotProvisionedError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    if tenant_id != "default":
        raise HTTPException(
            status_code=503,
            detail={
                "code": "tenant_isolation_unavailable",
                "message": "当前存储不支持多租户隔离",
            },
        )
    return root


def get_tenant_agent(
    actor: ActorContext = Depends(get_actor_context),
) -> ContractReviewAgent:
    """Return the isolated mutable Agent instance for an authenticated tenant."""
    return get_agent_for_tenant(_authenticated_tenant_id(actor))


def _authenticated_tenant_id(actor: ActorContext) -> str:
    tenant_id = getattr(actor, "tenant_id", None)
    normalized = tenant_id.strip() if isinstance(tenant_id, str) else ""
    if not normalized:
        raise RuntimeError("Authenticated ActorContext must contain a tenant_id")
    return normalized

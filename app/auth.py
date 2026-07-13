"""API-key authentication and provider-neutral enterprise identity helpers.

Local development can leave both authentication settings empty. Production
uses hashed multi-credential metadata, the legacy single key, or both during a
rolling migration.
"""
from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Callable

from fastapi import Depends, Header, HTTPException

from app.config import settings


@dataclass(frozen=True, slots=True)
class ActorContext:
    """Authenticated caller identity used by authorization and audit.

    The shape is provider-neutral and can later be populated by OIDC or
    service-account authentication without changing route dependencies.
    """

    actor_id: str
    roles: frozenset[str]
    scopes: frozenset[str]
    auth_method: str
    tenant_id: str = "default"
    credential_id: str = ""

    def __post_init__(self) -> None:
        if not self.credential_id:
            object.__setattr__(self, "credential_id", f"{self.auth_method}:{self.actor_id}")


def get_actor_context(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None),
) -> ActorContext:
    """Authenticate a request and return its enterprise identity context.

    Empty `settings.app_api_key` deliberately disables auth for local use and
    tests.  Local compatibility is explicit rather than anonymous: it receives
    a development-only system-admin actor and remains forbidden in production.
    """
    expected = settings.app_api_key
    try:
        credentials = settings.api_credentials
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="服务认证配置不完整") from exc
    if not expected and not credentials:
        if settings.is_production:
            raise HTTPException(status_code=503, detail="服务认证配置不完整")
        return ActorContext(
            actor_id="local-development",
            roles=frozenset({"system_admin"}),
            scopes=frozenset({"*"}),
            auth_method="development_auth_disabled",
            tenant_id="default",
            credential_id="development-auth-disabled",
        )

    bearer = None
    if authorization and authorization.lower().startswith("bearer "):
        bearer = authorization[7:].strip()

    provided = x_api_key or bearer or ""
    provided_digest = hashlib.sha256(provided.encode("utf-8")).hexdigest()
    matched_credential = None
    for credential in credentials:
        if secrets.compare_digest(provided_digest, credential.key_sha256):
            matched_credential = credential

    legacy_matches = bool(expected) and secrets.compare_digest(provided, expected)
    if matched_credential is not None:
        is_expired = (
            matched_credential.expires_at is not None
            and matched_credential.expires_at <= datetime.now(UTC)
        )
        if not matched_credential.revoked and not is_expired:
            return ActorContext(
                actor_id=matched_credential.actor_id,
                roles=matched_credential.roles,
                scopes=matched_credential.scopes,
                auth_method="hashed_api_key",
                tenant_id=matched_credential.tenant_id,
                credential_id=matched_credential.credential_id,
            )
    if legacy_matches:
        return ActorContext(
            actor_id="legacy-api-key",
            roles=frozenset({"system_admin"}),
            scopes=frozenset({"*"}),
            auth_method="api_key",
            tenant_id="default",
            credential_id="legacy-api-key",
        )
    raise HTTPException(status_code=401, detail="未授权:缺少或无效的 API key")


def require_api_key(
    actor: ActorContext = Depends(get_actor_context),
) -> ActorContext:
    """Backward-compatible authentication dependency returning the caller."""
    return actor


def require_roles(*allowed_roles: str) -> Callable[..., ActorContext]:
    """Build a dependency that allows a caller having any listed role."""
    allowed = frozenset(role.strip() for role in allowed_roles if role.strip())
    if not allowed:
        raise ValueError("require_roles needs at least one role")

    def authorize(actor: ActorContext = Depends(get_actor_context)) -> ActorContext:
        if actor.roles.isdisjoint(allowed):
            raise HTTPException(status_code=403, detail="权限不足:当前角色不能执行此操作")
        return actor

    return authorize


def require_scopes(*required_scopes: str) -> Callable[..., ActorContext]:
    """Build a dependency requiring every listed scope; ``*`` is a wildcard."""
    required = frozenset(scope.strip() for scope in required_scopes if scope.strip())
    if not required:
        raise ValueError("require_scopes needs at least one scope")

    def authorize(actor: ActorContext = Depends(get_actor_context)) -> ActorContext:
        if "*" not in actor.scopes and not required.issubset(actor.scopes):
            raise HTTPException(status_code=403, detail="权限不足:缺少所需授权范围")
        return actor

    return authorize

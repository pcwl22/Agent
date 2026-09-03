"""Authoritative frontend capability projection for an authenticated actor."""
from __future__ import annotations

from pydantic import BaseModel, Field

from app.auth import ActorContext


class FrontendCapabilities(BaseModel):
    contract_review: bool = False
    evaluation_read: bool = False
    evaluation_write: bool = False
    evaluation_verify: bool = False
    rules_read: bool = False
    rules_test: bool = False
    rules_break_glass: bool = False
    rules_version_write: bool = False
    iteration_evaluate: bool = False
    iteration_read: bool = False
    iteration_deploy: bool = False
    iteration_approve: bool = False
    iteration_rollback: bool = False
    iteration_delete: bool = False
    audit_read: bool = False


class AuthMeResponse(BaseModel):
    schema_version: int = 1
    actor_id: str
    tenant_id: str
    credential_id: str
    auth_method: str
    local_development: bool = False
    roles: list[str] = Field(default_factory=list)
    scopes: list[str] = Field(default_factory=list)
    capabilities: FrontendCapabilities


def build_auth_me_response(actor: ActorContext) -> AuthMeResponse:
    """Project backend authorization policy without exposing credential secrets."""
    return AuthMeResponse(
        actor_id=actor.actor_id,
        tenant_id=actor.tenant_id,
        credential_id=actor.credential_id,
        auth_method=actor.auth_method,
        local_development=actor.auth_method == "development_auth_disabled",
        roles=sorted(actor.roles),
        scopes=sorted(actor.scopes),
        capabilities=FrontendCapabilities(
            contract_review=_has_scopes(actor, "contract:review"),
            evaluation_read=_has_scopes(actor, "evaluation:read"),
            evaluation_write=_has_scopes(actor, "evaluation:write"),
            evaluation_verify=(
                _has_any_role(actor, "evaluation_curator", "system_admin")
                and _has_scopes(actor, "evaluation:verify")
            ),
            rules_read=_has_scopes(actor, "rules:read"),
            rules_test=_has_scopes(actor, "rules:test"),
            rules_break_glass=(
                _has_any_role(actor, "system_admin")
                and _has_scopes(actor, "rules:break_glass")
            ),
            rules_version_write=(
                _has_any_role(actor, "system_admin")
                and _has_scopes(actor, "rules:version:write")
            ),
            iteration_evaluate=(
                _has_any_role(actor, "rule_proposer", "automation", "system_admin")
                and _has_scopes(actor, "iteration:evaluate")
            ),
            iteration_read=_has_scopes(actor, "iteration:read"),
            iteration_deploy=(
                _has_any_role(actor, "release_manager", "system_admin")
                and _has_scopes(actor, "iteration:deploy")
            ),
            iteration_approve=(
                _has_any_role(actor, "rule_approver", "system_admin")
                and _has_scopes(actor, "iteration:approve")
            ),
            iteration_rollback=(
                _has_any_role(actor, "release_manager", "system_admin")
                and _has_scopes(actor, "iteration:rollback")
            ),
            iteration_delete=(
                _has_any_role(actor, "system_admin")
                and _has_scopes(actor, "iteration:delete")
            ),
            audit_read=_has_scopes(actor, "audit:read"),
        ),
    )


def _has_any_role(actor: ActorContext, *roles: str) -> bool:
    return not actor.roles.isdisjoint(roles)


def _has_scopes(actor: ActorContext, *scopes: str) -> bool:
    return "*" in actor.scopes or set(scopes).issubset(actor.scopes)

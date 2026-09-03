"""TDD contract for the authenticated capability manifest."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import api
from app.auth import ActorContext, get_actor_context


def _actor(
    actor_id: str,
    *,
    roles: set[str],
    scopes: set[str],
    auth_method: str = "test",
) -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        tenant_id="tenant-a",
        credential_id=f"credential-{actor_id}",
        roles=frozenset(roles),
        scopes=frozenset(scopes),
        auth_method=auth_method,
    )


def _get_identity(actor: ActorContext) -> dict:
    api.app.dependency_overrides[get_actor_context] = lambda: actor
    try:
        response = TestClient(api.app).get("/auth/me")
    finally:
        api.app.dependency_overrides.pop(get_actor_context, None)
    assert response.status_code == 200, response.text
    return response.json()


def test_auth_me_requires_role_and_scope_for_break_glass() -> None:
    role_only = _get_identity(
        _actor("role-only", roles={"system_admin"}, scopes={"rules:read"})
    )
    scope_only = _get_identity(
        _actor(
            "scope-only",
            roles={"contract_reviewer"},
            scopes={"rules:break_glass"},
        )
    )
    authorized = _get_identity(
        _actor(
            "authorized",
            roles={"system_admin"},
            scopes={"rules:break_glass", "rules:version:write"},
        )
    )

    assert role_only["capabilities"]["rules_break_glass"] is False
    assert scope_only["capabilities"]["rules_break_glass"] is False
    assert authorized["capabilities"]["rules_break_glass"] is True
    assert authorized["capabilities"]["rules_version_write"] is True


def test_auth_me_reports_iteration_capabilities_from_authoritative_policy() -> None:
    identity = _get_identity(
        _actor(
            "approver",
            roles={"rule_approver"},
            scopes={"iteration:approve", "rules:read", "rules:test"},
        )
    )

    assert identity["capabilities"] == {
        "contract_review": False,
        "evaluation_read": False,
        "evaluation_write": False,
        "evaluation_verify": False,
        "iteration_approve": True,
        "iteration_deploy": False,
        "iteration_delete": False,
        "iteration_evaluate": False,
        "iteration_read": False,
        "iteration_rollback": False,
        "rules_break_glass": False,
        "rules_read": True,
        "rules_test": True,
        "rules_version_write": False,
        "audit_read": False,
    }


def test_auth_me_iteration_delete_requires_dedicated_scope() -> None:
    read_only = _get_identity(
        _actor("reader", roles={"system_admin"}, scopes={"iteration:read"})
    )
    delete = _get_identity(
        _actor("deleter", roles={"system_admin"}, scopes={"iteration:delete"})
    )

    assert read_only["capabilities"]["iteration_delete"] is False
    assert delete["capabilities"]["iteration_delete"] is True


def test_auth_me_local_development_keeps_existing_admin_experience() -> None:
    identity = _get_identity(
        _actor(
            "local-development",
            roles={"system_admin"},
            scopes={"*"},
            auth_method="development_auth_disabled",
        )
    )

    assert identity["local_development"] is True
    assert all(identity["capabilities"].values())


def test_auth_me_does_not_expose_credential_secrets() -> None:
    identity = _get_identity(
        _actor("reviewer", roles={"contract_reviewer"}, scopes={"rules:read"})
    )

    assert identity["schema_version"] == 1
    assert identity["actor_id"] == "reviewer"
    assert identity["tenant_id"] == "tenant-a"
    assert identity["credential_id"] == "credential-reviewer"
    assert "key" not in identity
    assert "key_sha256" not in identity
    assert identity["roles"] == ["contract_reviewer"]
    assert identity["scopes"] == ["rules:read"]


def test_auth_me_exposes_canary_deployment_as_a_separate_capability() -> None:
    identity = _get_identity(
        _actor(
            "release-manager",
            roles={"release_manager"},
            scopes={"iteration:deploy"},
        )
    )

    assert identity["capabilities"]["iteration_deploy"] is True
    assert identity["capabilities"]["iteration_rollback"] is False


def test_auth_me_requires_curator_role_and_evaluation_verify_scope() -> None:
    role_only = _get_identity(
        _actor("role-only", roles={"evaluation_curator"}, scopes=set())
    )
    scope_only = _get_identity(
        _actor(
            "scope-only",
            roles={"contract_reviewer"},
            scopes={"evaluation:verify"},
        )
    )
    authorized = _get_identity(
        _actor(
            "curator",
            roles={"evaluation_curator"},
            scopes={"evaluation:verify"},
        )
    )

    assert role_only["capabilities"]["evaluation_verify"] is False
    assert scope_only["capabilities"]["evaluation_verify"] is False
    assert authorized["capabilities"]["evaluation_verify"] is True


def test_auth_me_exposes_evaluation_write_from_scope() -> None:
    readonly = _get_identity(
        _actor("readonly", roles={"contract_reviewer"}, scopes={"evaluation:read"})
    )
    writer = _get_identity(
        _actor("writer", roles={"contract_reviewer"}, scopes={"evaluation:write"})
    )

    assert readonly["capabilities"]["evaluation_write"] is False
    assert writer["capabilities"]["evaluation_write"] is True

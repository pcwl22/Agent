"""TDD contract for the first enterprise identity and RBAC slice."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import api, dependencies
from app.api_helpers import audit
from app.config import settings
from app.auth import (
    ActorContext,
    get_actor_context,
    require_api_key,
    require_roles,
    require_scopes,
)


def _actor(
    actor_id: str,
    *,
    roles: set[str] | None = None,
    scopes: set[str] | None = None,
) -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        tenant_id="default",
        credential_id="credential-test",
        roles=frozenset(roles or set()),
        scopes=frozenset(scopes or set()),
        auth_method="test",
    )


def test_require_roles_and_scopes_are_independently_testable() -> None:
    app = FastAPI()

    @app.get("/approve")
    def approve(
        actor: ActorContext = Depends(require_roles("rule_approver", "system_admin")),
    ) -> dict:
        return {"actor_id": actor.actor_id}

    @app.get("/evaluate")
    def evaluate(
        actor: ActorContext = Depends(require_scopes("iteration:evaluate")),
    ) -> dict:
        return {"actor_id": actor.actor_id}

    client = TestClient(app)
    app.dependency_overrides[get_actor_context] = lambda: _actor(
        "approver-7",
        roles={"rule_approver"},
        scopes={"iteration:evaluate"},
    )
    assert client.get("/approve").json() == {"actor_id": "approver-7"}
    assert client.get("/evaluate").json() == {"actor_id": "approver-7"}

    app.dependency_overrides[get_actor_context] = lambda: _actor(
        "reviewer-4",
        roles={"contract_reviewer"},
        scopes={"contract:review"},
    )
    assert client.get("/approve").status_code == 403
    assert client.get("/evaluate").status_code == 403


def test_actor_context_derives_credential_id_for_legacy_callers() -> None:
    actor = ActorContext(
        actor_id="legacy-constructor",
        roles=frozenset(),
        scopes=frozenset(),
        auth_method="test",
    )

    assert actor.tenant_id == "default"
    assert actor.credential_id == "test:legacy-constructor"


def test_configured_legacy_api_key_maps_to_system_admin(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "app_api_key", "legacy-secret")
    identity_app = FastAPI()

    @identity_app.get("/whoami")
    def whoami(actor: ActorContext = Depends(require_api_key)) -> dict:
        return {
            "actor_id": actor.actor_id,
            "tenant_id": actor.tenant_id,
            "credential_id": actor.credential_id,
            "roles": sorted(actor.roles),
        }

    identity_response = TestClient(identity_app).get(
        "/whoami", headers={"Authorization": "Bearer legacy-secret"}
    )
    assert identity_response.json() == {
        "actor_id": "legacy-api-key",
        "tenant_id": "default",
        "credential_id": "legacy-api-key",
        "roles": ["system_admin"],
    }

    client = TestClient(api.app)

    assert client.post("/iterations/autonomous-cycle", json={}).status_code == 401
    # Reaching the PostgreSQL capability check proves authentication and RBAC passed.
    response = client.post(
        "/iterations/autonomous-cycle",
        json={},
        headers={"X-API-Key": "legacy-secret"},
    )
    assert response.status_code == 503


def test_iteration_control_routes_enforce_distinct_roles() -> None:
    client = TestClient(api.app)

    dependencies_override = api.app.dependency_overrides
    try:
        dependencies_override[get_actor_context] = lambda: _actor(
            "reviewer-4", roles={"contract_reviewer"}
        )
        assert client.post("/iterations/autonomous-cycle", json={}).status_code == 403
        assert client.post(
            "/iterations/run-1/approve", json={"actor": "claimed-approver"}
        ).status_code == 403
        assert client.post(
            "/iterations/run-1/rollback",
            json={"actor": "claimed-manager", "reason": "regression"},
        ).status_code == 403

        dependencies_override[get_actor_context] = lambda: _actor(
            "automation-1", roles={"automation"}, scopes={"iteration:evaluate"}
        )
        assert client.post("/iterations/autonomous-cycle", json={}).status_code == 503

        dependencies_override[get_actor_context] = lambda: _actor(
            "approver-1", roles={"rule_approver"}, scopes={"iteration:approve"}
        )
        assert client.post(
            "/iterations/run-1/approve", json={"actor": "claimed-approver"}
        ).status_code == 503

        dependencies_override[get_actor_context] = lambda: _actor(
            "release-1", roles={"release_manager"}, scopes={"iteration:rollback"}
        )
        assert client.post(
            "/iterations/run-1/rollback",
            json={"actor": "claimed-manager", "reason": "regression"},
        ).status_code == 503
    finally:
        dependencies_override.pop(get_actor_context, None)


def test_rule_runtime_break_glass_requires_system_admin_and_scope() -> None:
    client = TestClient(api.app)
    overrides = api.app.dependency_overrides
    endpoint = "/rules/R-PATTERN-PAYMENT-CYCLE"
    try:
        overrides[get_actor_context] = lambda: _actor(
            "approver-with-scope",
            roles={"rule_approver"},
            scopes={"rules:break_glass"},
        )
        assert client.patch(endpoint, json={"enabled": False}).status_code == 403

        overrides[get_actor_context] = lambda: _actor(
            "admin-without-scope",
            roles={"system_admin"},
            scopes={"rules:read"},
        )
        assert client.patch(endpoint, json={"enabled": False}).status_code == 403

        overrides[get_actor_context] = lambda: _actor(
            "break-glass-admin",
            roles={"system_admin"},
            scopes={"rules:break_glass"},
        )
        assert client.patch(endpoint, json={"enabled": False}).status_code == 200
        assert client.patch(endpoint, json={"enabled": True}).status_code == 200
        assert client.delete("/rules/missing-rule").status_code == 404
        assert client.post("/rules/versions/missing-version/rollback").status_code == 404
    finally:
        overrides.pop(get_actor_context, None)


def test_rule_version_write_uses_dedicated_scope_and_read_test_remain_authenticated() -> None:
    client = TestClient(api.app)
    overrides = api.app.dependency_overrides
    try:
        overrides[get_actor_context] = lambda: _actor(
            "reviewer",
            roles={"contract_reviewer"},
            scopes={"contract:review", "rules:read", "rules:test"},
        )
        assert client.get("/rules").status_code == 200
        assert client.post("/rules/test", json={"text": "应在90日内付款。"}).status_code == 200
        assert client.post("/rules/versions", json={"message": "forbidden"}).status_code == 403

        overrides[get_actor_context] = lambda: _actor(
            "admin-break-glass-only",
            roles={"system_admin"},
            scopes={"rules:break_glass"},
        )
        assert client.post("/rules/versions", json={"message": "wrong-scope"}).status_code == 403

        overrides[get_actor_context] = lambda: _actor(
            "admin-version-writer",
            roles={"system_admin"},
            scopes={"rules:version:write"},
        )
        assert client.delete("/rules/versions/missing-version").status_code == 403
    finally:
        overrides.pop(get_actor_context, None)


@pytest.mark.parametrize(
    ("path", "body", "role", "scope"),
    [
        ("/iterations", {"candidate_id": "missing", "mode": "shadow"}, "rule_proposer", "iteration:evaluate"),
        ("/iterations/autonomous-cycle", {}, "automation", "iteration:evaluate"),
        ("/iterations/missing/canary", {}, "release_manager", "iteration:deploy"),
        ("/iterations/missing/approve", {"actor": "claimed"}, "rule_approver", "iteration:approve"),
        ("/iterations/missing/rollback", {"actor": "claimed", "reason": "test"}, "release_manager", "iteration:rollback"),
    ],
)
def test_iteration_writes_require_corresponding_role_and_scope(path, body, role, scope) -> None:
    client = TestClient(api.app)
    overrides = api.app.dependency_overrides
    try:
        overrides[get_actor_context] = lambda: _actor("role-only", roles={role}, scopes=set())
        assert client.post(path, json=body).status_code == 403

        overrides[get_actor_context] = lambda: _actor(
            "scope-only", roles={"contract_reviewer"}, scopes={scope}
        )
        assert client.post(path, json=body).status_code == 403

        overrides[get_actor_context] = lambda: _actor("authorized", roles={role}, scopes={scope})
        assert client.post(path, json=body).status_code != 403
    finally:
        overrides.pop(get_actor_context, None)


@pytest.mark.parametrize(
    "path",
    [
        "/iterations",
        "/iterations/missing",
        "/canary-deployments",
        "/canary-deployments/missing",
    ],
)
def test_iteration_control_plane_reads_require_iteration_read_scope(path) -> None:
    client = TestClient(api.app)
    overrides = api.app.dependency_overrides
    try:
        overrides[get_actor_context] = lambda: _actor(
            "contract-only",
            roles={"contract_reviewer"},
            scopes={"contract:review"},
        )
        assert client.get(path).status_code == 403

        overrides[get_actor_context] = lambda: _actor(
            "iteration-reader",
            roles={"contract_reviewer"},
            scopes={"iteration:read"},
        )
        assert client.get(path).status_code != 403
    finally:
        overrides.pop(get_actor_context, None)


def test_iteration_delete_requires_system_admin_and_dedicated_delete_scope() -> None:
    client = TestClient(api.app)
    overrides = api.app.dependency_overrides
    try:
        overrides[get_actor_context] = lambda: _actor(
            "reader",
            roles={"contract_reviewer"},
            scopes={"iteration:read"},
        )
        assert client.delete("/iterations/missing").status_code == 403

        overrides[get_actor_context] = lambda: _actor(
            "admin-no-read",
            roles={"system_admin"},
            scopes=set(),
        )
        assert client.delete("/iterations/missing").status_code == 403

        overrides[get_actor_context] = lambda: _actor(
            "admin-reader",
            roles={"system_admin"},
            scopes={"iteration:read"},
        )
        assert client.delete("/iterations/missing").status_code == 403

        overrides[get_actor_context] = lambda: _actor(
            "admin-delete",
            roles={"system_admin"},
            scopes={"iteration:delete"},
        )
        # The in-memory test store does not implement the PostgreSQL delete
        # transaction, so authorization succeeds and the route returns 503.
        assert client.delete("/iterations/missing").status_code == 503
    finally:
        overrides.pop(get_actor_context, None)


@pytest.mark.parametrize(
    ("method", "path", "required_scope"),
    [
        ("POST", "/evaluation/runs", "evaluation:write"),
        ("DELETE", "/evaluation/runs", "evaluation:write"),
        ("POST", "/evaluation/real-samples", "evaluation:write"),
        ("PATCH", "/evaluation/real-samples/sample-x", "evaluation:write"),
        ("DELETE", "/evaluation/real-samples/sample-x", "evaluation:write"),
        ("POST", "/feedback/rule-improvements/R-X/real-sample", "evaluation:write"),
        ("POST", "/feedback/rule-improvements/R-X/rule-candidate", "evaluation:write"),
        ("POST", "/feedback/rule-candidates/cand-x/reject", "evaluation:write"),
        ("DELETE", "/report/rpt-x", "reports:delete"),
    ],
)
def test_destructive_evaluation_and_report_routes_require_write_scopes(
    method, path, required_scope
) -> None:
    """最小权限只读凭证不得执行破坏性/治理输入操作(修复:此前仅要求通过认证)。"""
    client = TestClient(api.app)
    overrides = api.app.dependency_overrides
    try:
        overrides[get_actor_context] = lambda: _actor(
            "readonly",
            roles={"contract_reviewer"},
            scopes={"rules:read", "contract:review"},
        )
        assert client.request(method, path).status_code == 403

        overrides[get_actor_context] = lambda: _actor(
            "writer",
            roles={"contract_reviewer"},
            scopes={required_scope, "contract:review"}
            if required_scope == "reports:delete"
            else {required_scope},
        )
        # 授权后进入业务逻辑(目标不存在时为 404/400 等,但不再是 403)
        assert client.request(method, path).status_code != 403
    finally:
        overrides.pop(get_actor_context, None)


@pytest.mark.parametrize(
    ("method", "path", "required_scope"),
    [
        ("GET", "/reports", "contract:review"),
        ("POST", "/review", "contract:review"),
        ("POST", "/review-jobs", "contract:review"),
        ("GET", "/report/missing", "contract:review"),
        ("PATCH", "/report/missing/finding/missing", "contract:review"),
        ("POST", "/report/missing/findings", "contract:review"),
        ("PATCH", "/report/missing/clause/missing", "contract:review"),
        ("GET", "/evaluation/summary", "evaluation:read"),
        ("GET", "/evaluation/real-samples", "evaluation:read"),
        ("GET", "/feedback/summary", "evaluation:read"),
        ("GET", "/feedback/rule-candidates", "evaluation:read"),
        ("GET", "/audit-logs", "audit:read"),
    ],
)
def test_business_read_and_review_routes_require_dedicated_scopes(
    method, path, required_scope
) -> None:
    client = TestClient(api.app)
    overrides = api.app.dependency_overrides
    try:
        overrides[get_actor_context] = lambda: _actor(
            "unrelated",
            roles={"automation"},
            scopes={"iteration:evaluate"},
        )
        assert client.request(method, path).status_code == 403

        overrides[get_actor_context] = lambda: _actor(
            "authorized",
            roles={"contract_reviewer"},
            scopes={required_scope},
        )
        assert client.request(method, path).status_code != 403
    finally:
        overrides.pop(get_actor_context, None)


def test_audit_records_authenticated_actor_separately_from_claimed_actor() -> None:
    store = dependencies.get_store()
    actor = _actor(
        "approver-7",
        roles={"rule_approver"},
        scopes={"iteration:approve"},
    )

    audit(
        "iteration.approve",
        "iteration",
        "run-1",
        {"claimed_actor": "legacy-body-value"},
        store=store,
        actor=actor,
    )

    detail = store.views.audit.list_audit_logs()[0].detail
    assert detail["claimed_actor"] == "legacy-body-value"
    assert detail["actor_id"] == "approver-7"
    assert detail["actor_roles"] == ["rule_approver"]
    assert detail["actor_scopes"] == ["iteration:approve"]
    assert detail["tenant_id"] == "default"
    assert detail["credential_id"] == "credential-test"


def test_audit_failure_is_best_effort_by_default_and_fail_closed_when_critical() -> None:
    from app.postgres_store import AuditWriteError

    class FailingStore:
        def add_audit(self, *_args, **_kwargs):
            raise OSError("audit backend unavailable")

    store = FailingStore()
    audit("access.view", "report", "r-1", store=store)
    with pytest.raises(AuditWriteError, match="关键审计日志写入失败"):
        audit("report.delete", "report", "r-1", store=store, critical=True)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _credential(
    *,
    credential_id: str,
    key: str,
    actor_id: str,
    tenant_id: str,
    roles: list[str],
    scopes: list[str],
    expires_at: str | None = None,
    revoked: bool = False,
) -> dict:
    return {
        "credential_id": credential_id,
        "actor_id": actor_id,
        "tenant_id": tenant_id,
        "roles": roles,
        "scopes": scopes,
        "key_sha256": _sha256(key),
        "expires_at": expires_at,
        "revoked": revoked,
    }


def test_hashed_credentials_map_distinct_roles_and_tenants(monkeypatch) -> None:
    from app.config import settings

    credentials = [
        _credential(
            credential_id="automation-prod",
            key="automation-secret",
            actor_id="automation-1",
            tenant_id="tenant-a",
            roles=["automation"],
            scopes=["iteration:evaluate"],
        ),
        _credential(
            credential_id="approver-prod",
            key="approver-secret",
            actor_id="approver-7",
            tenant_id="tenant-b",
            roles=["rule_approver"],
            scopes=["iteration:approve"],
        ),
    ]
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "app_api_credentials_json", json.dumps(credentials))

    identity_app = FastAPI()

    @identity_app.get("/whoami")
    def whoami(actor: ActorContext = Depends(require_api_key)) -> dict:
        return {
            "actor_id": actor.actor_id,
            "tenant_id": actor.tenant_id,
            "credential_id": actor.credential_id,
            "roles": sorted(actor.roles),
            "scopes": sorted(actor.scopes),
            "auth_method": actor.auth_method,
        }

    @identity_app.get("/automate")
    def automate(
        actor: ActorContext = Depends(require_roles("automation")),
    ) -> dict:
        return {"tenant_id": actor.tenant_id}

    @identity_app.get("/approve")
    def approve(
        actor: ActorContext = Depends(require_roles("rule_approver")),
    ) -> dict:
        return {"tenant_id": actor.tenant_id}

    client = TestClient(identity_app)
    automation = client.get("/whoami", headers={"X-API-Key": "automation-secret"})
    approver = client.get(
        "/whoami", headers={"Authorization": "Bearer approver-secret"}
    )

    assert automation.json() == {
        "actor_id": "automation-1",
        "tenant_id": "tenant-a",
        "credential_id": "automation-prod",
        "roles": ["automation"],
        "scopes": ["iteration:evaluate"],
        "auth_method": "hashed_api_key",
    }
    assert approver.json() == {
        "actor_id": "approver-7",
        "tenant_id": "tenant-b",
        "credential_id": "approver-prod",
        "roles": ["rule_approver"],
        "scopes": ["iteration:approve"],
        "auth_method": "hashed_api_key",
    }
    assert client.get(
        "/automate", headers={"X-API-Key": "automation-secret"}
    ).json() == {"tenant_id": "tenant-a"}
    assert client.get(
        "/approve", headers={"X-API-Key": "automation-secret"}
    ).status_code == 403
    assert client.get(
        "/approve", headers={"X-API-Key": "approver-secret"}
    ).json() == {"tenant_id": "tenant-b"}


def test_revoked_expired_and_wrong_hashed_credentials_return_401(monkeypatch) -> None:
    from app.config import settings

    credentials = [
        _credential(
            credential_id="revoked",
            key="revoked-secret",
            actor_id="actor-revoked",
            tenant_id="tenant-a",
            roles=["automation"],
            scopes=[],
            revoked=True,
        ),
        _credential(
            credential_id="expired",
            key="expired-secret",
            actor_id="actor-expired",
            tenant_id="tenant-b",
            roles=["rule_approver"],
            scopes=[],
            expires_at=(datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
        ),
    ]
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "app_api_credentials_json", json.dumps(credentials))

    identity_app = FastAPI()

    @identity_app.get("/whoami")
    def whoami(actor: ActorContext = Depends(require_api_key)) -> dict:
        return {"actor_id": actor.actor_id}

    client = TestClient(identity_app)
    for key in ("revoked-secret", "expired-secret", "wrong-secret"):
        response = client.get("/whoami", headers={"X-API-Key": key})
        assert response.status_code == 401
        assert response.json()["detail"] == "未授权:缺少或无效的 API key"


def test_revoked_hashed_credential_cannot_fall_back_to_duplicate_legacy_key(
    monkeypatch,
) -> None:
    from app.config import settings

    credential = _credential(
        credential_id="revoked-duplicate",
        key="same-secret",
        actor_id="revoked-actor",
        tenant_id="tenant-a",
        roles=["automation"],
        scopes=[],
        revoked=True,
    )
    monkeypatch.setattr(settings, "app_api_key", "same-secret")
    monkeypatch.setattr(settings, "app_api_credentials_json", json.dumps([credential]))

    identity_app = FastAPI()

    @identity_app.get("/whoami")
    def whoami(actor: ActorContext = Depends(require_api_key)) -> dict:
        return {"actor_id": actor.actor_id}

    response = TestClient(identity_app).get(
        "/whoami", headers={"X-API-Key": "same-secret"}
    )
    assert response.status_code == 401


def test_configured_hash_not_plaintext_is_used_for_authentication(monkeypatch) -> None:
    from app.config import settings

    credential = _credential(
        credential_id="reviewer",
        key="real-secret",
        actor_id="reviewer-1",
        tenant_id="tenant-a",
        roles=["contract_reviewer"],
        scopes=["contract:review"],
    )
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "app_api_credentials_json", json.dumps([credential]))

    identity_app = FastAPI()

    @identity_app.get("/whoami")
    def whoami(actor: ActorContext = Depends(require_api_key)) -> dict:
        return {"actor_id": actor.actor_id}

    client = TestClient(identity_app)
    assert client.get(
        "/whoami", headers={"X-API-Key": credential["key_sha256"]}
    ).status_code == 401
    assert client.get(
        "/whoami", headers={"X-API-Key": "real-secret"}
    ).status_code == 200


def test_legacy_api_key_rejects_non_ascii_without_server_error(monkeypatch):
    monkeypatch.setattr(settings, "app_api_key", "legacy-secret")
    monkeypatch.setattr(settings, "app_api_credentials_json", "[]")

    with pytest.raises(HTTPException) as exc_info:
        get_actor_context(
            session_cookie=None,
            x_api_key="中文密钥",
            authorization=None,
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "未授权:缺少或无效的 API key"


def test_hashed_auth_compares_every_configured_digest(monkeypatch) -> None:
    import app.auth as auth_module
    from app.config import settings

    credentials = [
        _credential(
            credential_id="first",
            key="first-secret",
            actor_id="actor-1",
            tenant_id="tenant-a",
            roles=["automation"],
            scopes=[],
        ),
        _credential(
            credential_id="second",
            key="second-secret",
            actor_id="actor-2",
            tenant_id="tenant-b",
            roles=["rule_approver"],
            scopes=[],
        ),
    ]
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "app_api_credentials_json", json.dumps(credentials))
    original_compare_digest = auth_module.secrets.compare_digest
    comparisons: list[tuple[str, str]] = []

    def record_compare(left: str, right: str) -> bool:
        comparisons.append((left, right))
        return original_compare_digest(left, right)

    monkeypatch.setattr(auth_module.secrets, "compare_digest", record_compare)
    actor = auth_module.get_actor_context(x_api_key="first-secret", authorization=None)

    assert actor.credential_id == "first"
    assert len(comparisons) == 2
    assert [right for _, right in comparisons] == [
        credential["key_sha256"] for credential in credentials
    ]

"""System capability flags exposed to operator consoles."""

from app.ports.views import attach_aggregate_views

import hashlib
import json

from app.agent import ContractReviewAgent
from app.auth import ActorContext
from app.config import settings
from app.routers.system import health
from app.storage import InMemoryStore


def test_health_exposes_iteration_auto_promote_as_read_only_capability(monkeypatch, inmemory_store):
    monkeypatch.setattr(settings, "iteration_auto_promote_enabled", True)
    monkeypatch.setattr(settings, "max_upload_mb", 27)

    response = health(store=inmemory_store, agent=ContractReviewAgent())

    assert response.iteration_auto_promote_enabled is True
    assert response.max_upload_mb == 27


def test_liveness_is_independent_from_database_and_rule_state():
    from app.routers.system import liveness

    assert liveness().model_dump() == {"status": "ok"}


def test_readiness_does_not_trust_a_pool_object_when_query_fails(monkeypatch):
    from app.routers import system

    class DisconnectedStore(InMemoryStore):
        _pool = object()

        def get_rule_runtime_revision(self):
            raise RuntimeError("disconnected")

    monkeypatch.setattr(settings, "database_url", "postgresql://test-only")
    monkeypatch.setattr(system.rule_service, "sync_rule_state", lambda *args, **kwargs: None)
    response = system._build_readiness(DisconnectedStore(), ("default",))
    assert response.checks["database"] == "error"
    assert response.status == "degraded"


def test_readiness_accepts_readonly_query_even_when_no_rule_row_exists(monkeypatch):
    from app.routers import system

    class ConnectedStore(InMemoryStore):
        calls = 0

        def get_rule_runtime_revision(self):
            self.calls += 1
            return None

    store = ConnectedStore()
    monkeypatch.setattr(settings, "database_url", "postgresql://test-only")
    monkeypatch.setattr(system.rule_service, "sync_rule_state", lambda *args, **kwargs: None)
    response = system._build_readiness(store, ("default",))
    assert store.calls == 1
    assert response.checks["database"] == "ok"


def test_readiness_checks_union_of_authenticated_and_worker_tenants(monkeypatch):
    from app.routers.system import _readiness_tenant_ids

    credential = {
        "credential_id": "tenant-a-user",
        "actor_id": "tenant-a-user",
        "tenant_id": "tenant-a",
        "roles": ["contract_reviewer"],
        "scopes": ["contract:review"],
        "key_sha256": hashlib.sha256(b"tenant-a-secret").hexdigest(),
        "expires_at": None,
        "revoked": False,
    }
    monkeypatch.setattr(settings, "app_api_credentials_json", json.dumps([credential]))
    monkeypatch.setattr(settings, "worker_tenant_ids", "default,tenant-a,tenant-worker")

    assert _readiness_tenant_ids() == ["default", "tenant-a", "tenant-worker"]


def test_readiness_cache_avoids_rechecking_within_ttl(monkeypatch, inmemory_store):
    from app.routers import system

    monkeypatch.setattr(settings, "readiness_cache_seconds", 60)
    system._readiness_cache.clear()
    calls = {"count": 0}

    def build(root_store, tenant_ids):
        calls["count"] += 1
        return system.ReadinessResponse(
            status="ok",
            llm_enabled=False,
            auth_enabled=False,
            persistent_store="memory",
            iteration_auto_promote_enabled=False,
            max_upload_mb=10,
            rule_count=1,
            rules_ready=True,
            checked_tenants=len(tenant_ids),
            ready_tenants=len(tenant_ids),
        )

    monkeypatch.setattr(system, "_build_readiness", build)
    assert system._cached_readiness(inmemory_store).status == "ok"
    assert system._cached_readiness(inmemory_store).status == "ok"
    assert calls["count"] == 1


def test_readiness_exposes_dependency_checks_and_rejects_critical_disk(monkeypatch, inmemory_store):
    from collections import namedtuple
    import shutil

    from app.routers import system

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage(10**9, 9 * 10**8, 50 * 1024**2))
    monkeypatch.setattr(settings, "database_url", "")
    monkeypatch.setattr(settings, "deepseek_api_key", "")

    result = system._build_readiness(inmemory_store, ("default",))

    assert result.status == "degraded"
    assert result.checks == {
        "database": "local_json_mode",
        "llm_provider": "disabled",
        "disk_space": "critical",
    }


def test_health_and_security_report_hashed_multi_credential_auth(monkeypatch, inmemory_store):
    from app.routers.system import security_policy

    credential = {
        "credential_id": "operator-1",
        "actor_id": "operator-1",
        "tenant_id": "tenant-a",
        "roles": ["auditor"],
        "scopes": ["audit:read"],
        "key_sha256": hashlib.sha256(b"secret").hexdigest(),
        "revoked": False,
    }
    monkeypatch.setattr(settings, "app_api_key", "")
    monkeypatch.setattr(settings, "app_api_credentials_json", json.dumps([credential]))

    assert health(store=inmemory_store, agent=ContractReviewAgent()).auth_enabled is True
    actor = ActorContext(
        actor_id="operator-1",
        tenant_id="tenant-a",
        roles=frozenset({"auditor"}),
        scopes=frozenset({"audit:read"}),
        auth_method="test",
    )
    assert security_policy(actor).auth_enabled is True


def test_security_policy_reports_postgresql_tenant_and_hash_chain_capabilities(monkeypatch):
    from app.routers.system import security_policy

    monkeypatch.setattr(settings, "database_url", "postgresql://example")

    policy = security_policy(
        ActorContext(
            actor_id="operator",
            tenant_id="tenant-a",
            roles=frozenset(),
            scopes=frozenset(),
            auth_method="test",
        )
    )

    assert policy.tenant_isolation == "postgresql_rls_from_actor_context"
    assert policy.audit_logging == "tenant_hash_chain_append_only"


def test_security_policy_uses_authenticated_tenant_llm_policy(monkeypatch):
    from app.routers.system import security_policy

    monkeypatch.setattr(
        settings,
        "llm_tenant_policies_json",
        '{"default":"allow_raw","tenant-b":"deny"}',
    )
    actor = ActorContext(
        actor_id="tenant-b-user",
        tenant_id="tenant-b",
        roles=frozenset(),
        scopes=frozenset(),
        auth_method="test",
    )

    assert security_policy(actor).external_llm_processing == "deny"


def test_health_does_not_write_shared_rule_state_and_reports_from_engine():
    # /health 无认证:探活绝不能触发 DB 写。规则状态缺失时不初始化,
    # readiness 从引擎自身已加载的规则读取(安全修复:未认证 GET 不再写库)。
    agent = ContractReviewAgent()

    class EmptySharedStore(InMemoryStore):
        def __init__(self):
            super().__init__()
            self.runtime_state = None
            self.initialization_calls = 0
            attach_aggregate_views(self)

        def get_rule_runtime_state(self):
            return self.runtime_state

        def save_rule_runtime_state(
            self,
            snapshot,
            *,
            expected_revision,
            active_version_id=None,
        ):
            self.initialization_calls += 1
            self.runtime_state = dict(
                snapshot,
                revision=1,
                active_version_id=active_version_id,
            )
            return dict(self.runtime_state)

    store = EmptySharedStore()

    response = health(store=store, agent=agent)

    assert store.initialization_calls == 0
    assert store.runtime_state is None
    assert response.status == "ok"
    assert response.rule_count == len(agent.rule_engine.list_rules())
    assert response.rule_count > 0
    assert response.rules_ready is True


def test_health_reports_existing_zero_rule_state_as_degraded():
    agent = ContractReviewAgent()
    empty_snapshot = agent.rule_engine.snapshot()
    empty_snapshot["rules"] = []

    class ExistingEmptySharedStore(InMemoryStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def get_rule_runtime_state(self):
            return dict(empty_snapshot, revision=3, active_version_id=None)

    response = health(store=ExistingEmptySharedStore(), agent=agent)

    assert response.status == "degraded"
    assert response.rule_count == 0
    assert response.rules_ready is False


def test_health_reports_all_disabled_rules_as_degraded():
    agent = ContractReviewAgent()
    disabled_snapshot = agent.rule_engine.snapshot()
    for rule in disabled_snapshot["rules"]:
        rule["enabled"] = False

    class DisabledSharedStore(InMemoryStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def get_rule_runtime_state(self):
            return dict(disabled_snapshot, revision=4, active_version_id=None)

    response = health(store=DisabledSharedStore(), agent=agent)

    assert response.status == "degraded"
    assert response.rule_count == len(disabled_snapshot["rules"])
    assert response.rules_ready is False


def test_production_health_is_degraded_until_signed_runtime_exists(monkeypatch):
    monkeypatch.setattr(settings, "app_environment", "production")
    agent = ContractReviewAgent()

    class MissingRuntimeStore(InMemoryStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def get_rule_runtime_state(self):
            return None

    response = health(store=MissingRuntimeStore(), agent=agent)

    assert response.status == "degraded"
    assert response.rule_count == 0
    assert response.rules_ready is False

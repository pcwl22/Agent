"""TDD contracts for tenant-scoped dependency factories."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import threading
import time

from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import dependencies, runtime
from app.auth import ActorContext, get_actor_context
from app.storage import InMemoryStore
from app.services.exceptions import TenantNotProvisionedError


def _actor(tenant_id: str, actor_id: str = "actor-1") -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        tenant_id=tenant_id,
        credential_id=f"credential-{actor_id}",
        roles=frozenset({"system_admin"}),
        scopes=frozenset({"*"}),
        auth_method="test",
    )


def test_tenant_store_uses_only_authenticated_actor_tenant() -> None:
    calls: list[str] = []

    class TenantStore:
        def __init__(self, tenant_id: str) -> None:
            self.tenant_id = tenant_id

    class RootStore:
        def for_tenant(self, tenant_id: str) -> TenantStore:
            calls.append(tenant_id)
            return TenantStore(tenant_id)

    app = FastAPI()
    root = RootStore()

    @app.get("/tenant-store")
    def tenant_store(
        store=Depends(dependencies.get_tenant_store),
    ) -> dict[str, str]:
        return {"tenant_id": store.tenant_id}

    app.dependency_overrides[get_actor_context] = lambda: _actor("tenant-a")
    app.dependency_overrides[dependencies.get_store] = lambda: root

    response = TestClient(app).get(
        "/tenant-store",
        params={"tenant_id": "tenant-b"},
        headers={"X-Tenant-ID": "tenant-b"},
    )

    assert response.json() == {"tenant_id": "tenant-a"}
    assert calls == ["tenant-a"]


def test_local_store_fails_closed_for_non_default_tenants() -> None:
    root = InMemoryStore()

    default_store = dependencies.get_tenant_store(actor=_actor("default"), root=root)
    assert default_store is root

    for tenant_id in ("tenant-a", "tenant-b"):
        try:
            dependencies.get_tenant_store(actor=_actor(tenant_id), root=root)
        except HTTPException as exc:
            assert exc.status_code == 503
            assert exc.detail == {
                "code": "tenant_isolation_unavailable",
                "message": "当前存储不支持多租户隔离",
            }
        else:
            raise AssertionError("non-default tenant must not use an unscoped local store")


def test_unknown_authenticated_tenant_returns_service_unavailable() -> None:
    class RootStore:
        def for_tenant(self, _tenant_id: str):
            raise TenantNotProvisionedError("当前凭证所属租户不存在或未启用")

    app = FastAPI()

    @app.get("/tenant-store")
    def tenant_store(store=Depends(dependencies.get_tenant_store)) -> dict:
        return {"tenant_id": store.tenant_id}

    app.dependency_overrides[get_actor_context] = lambda: _actor("missing-tenant")
    app.dependency_overrides[dependencies.get_store] = RootStore

    response = TestClient(app).get("/tenant-store")

    assert response.status_code == 503
    assert response.json()["detail"] == "当前凭证所属租户不存在或未启用"


def test_http_and_runtime_factories_share_identity_and_overrides() -> None:
    # FastAPI dependency_overrides relies on the original callable identity.
    assert dependencies.get_store is runtime.get_store
    assert dependencies.get_agent is runtime.get_agent
    store = InMemoryStore()
    dependencies.set_store_override(store)
    assert runtime.get_store() is store
    agent = runtime.get_agent_for_tenant("shared-factory")
    dependencies.set_agent_override(agent)
    assert runtime.get_agent() is agent
    assert dependencies.get_tenant_agent(_actor("shared-factory")) is agent


def test_tenant_agent_cache_reuses_within_tenant_and_isolates_tenants() -> None:
    tenant_a = dependencies.get_tenant_agent(_actor("tenant-a", "actor-a"))
    tenant_a_again = dependencies.get_tenant_agent(_actor("tenant-a", "actor-a-2"))
    tenant_b = dependencies.get_tenant_agent(_actor("tenant-b", "actor-b"))

    assert tenant_a is tenant_a_again
    assert tenant_a is not tenant_b


def test_worker_agent_helper_uses_same_tenant_cache_without_actor_context() -> None:
    tenant_a = dependencies.get_agent_for_tenant("tenant-a")
    tenant_a_again = dependencies.get_agent_for_tenant(" tenant-a ")
    tenant_b = dependencies.get_agent_for_tenant("tenant-b")

    assert tenant_a is tenant_a_again
    assert tenant_a is not tenant_b


def test_tenant_agent_first_access_is_concurrency_safe() -> None:
    actor = _actor("tenant-concurrent")

    with ThreadPoolExecutor(max_workers=8) as executor:
        agents = list(
            executor.map(
                lambda _index: dependencies.get_tenant_agent(actor),
                range(16),
            )
        )

    assert len({id(agent) for agent in agents}) == 1


def test_store_first_access_is_concurrency_safe(monkeypatch) -> None:
    built: list[object] = []
    build_lock = threading.Lock()

    class Store:
        def close(self) -> None:
            pass

    def build_store() -> Store:
        time.sleep(0.02)
        store = Store()
        with build_lock:
            built.append(store)
        return store

    dependencies.set_store_override(None)
    dependencies.close_store()
    monkeypatch.setattr(runtime, "_build_store", build_store)

    with ThreadPoolExecutor(max_workers=12) as executor:
        stores = list(executor.map(lambda _index: dependencies.get_store(), range(24)))

    assert len(built) == 1
    assert len({id(store) for store in stores}) == 1
    dependencies.close_store()


def test_tenant_agent_rule_revision_and_snapshot_do_not_leak() -> None:
    tenant_a = dependencies.get_tenant_agent(_actor("tenant-a"))
    tenant_b = dependencies.get_tenant_agent(_actor("tenant-b"))
    tenant_a_snapshot = tenant_a.rule_engine.snapshot()
    tenant_b_snapshot = tenant_b.rule_engine.snapshot()
    target_rule_id = tenant_a_snapshot["rules"][0]["id"]
    original_b_enabled = tenant_b_snapshot["rules"][0].get("enabled", True)
    tenant_a_snapshot["rules"][0]["enabled"] = not original_b_enabled
    tenant_a.rule_engine.apply_snapshot(tenant_a_snapshot)
    tenant_a.rule_engine._shared_revision = 41

    tenant_b_after = tenant_b.rule_engine.snapshot()

    assert tenant_b_after["rules"][0]["id"] == target_rule_id
    assert tenant_b_after["rules"][0].get("enabled", True) is original_b_enabled
    assert getattr(tenant_b.rule_engine, "_shared_revision", None) != 41


def test_reset_and_close_clear_tenant_agent_cache() -> None:
    actor = _actor("tenant-a")
    before_reset = dependencies.get_tenant_agent(actor)

    dependencies.reset_overrides()
    after_reset = dependencies.get_tenant_agent(actor)
    assert after_reset is not before_reset

    dependencies.close_store()
    after_close = dependencies.get_tenant_agent(actor)
    assert after_close is not after_reset


def test_tenant_agent_cache_evicts_least_recently_used_tenant(monkeypatch) -> None:
    dependencies.reset_overrides()
    monkeypatch.setattr(runtime.settings, "agent_cache_max_tenants", 2)
    first = dependencies.get_agent_for_tenant("tenant-lru-a")
    dependencies.get_agent_for_tenant("tenant-lru-b")
    dependencies.get_agent_for_tenant("tenant-lru-c")

    reloaded = dependencies.get_agent_for_tenant("tenant-lru-a")

    assert reloaded is not first

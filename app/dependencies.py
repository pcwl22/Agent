"""依赖注入接缝 —— 把全局单例(store / agent / settings)收敛到可注入的工厂。

为什么需要:
    原先 api.py 在模块导入期直接 `_STORE = PostgresStore(...)` / `_agent = ...`,
    测试无法替换,只能依赖真实 Postgres(`127.0.0.1:5432`)。这里提供:
      - get_store() / get_agent() / get_settings() 惰性单例工厂(生产路径)
      - get_tenant_store() / get_tenant_agent() 从认证身份绑定租户资源
      - set_store_override() / set_agent_override() 测试接缝(覆盖后所有调用方一致生效)
    路由用 `Depends(get_store)`;api.py 内部 helper 直接调用 get_store()。
    两条路径共享同一 override 变量,故测试注入对二者都生效。
"""
from __future__ import annotations

from collections import OrderedDict
from threading import RLock
from typing import Any, Optional

from fastapi import Depends, HTTPException

from app.agent import ContractReviewAgent
from app.auth import ActorContext, get_actor_context
from app.config import Settings, settings
from app.storage import JsonReportStore
from app.services.exceptions import TenantNotProvisionedError

# 惰性构建的单例(首次访问时创建,避免导入期副作用)
_store_singleton = None
_agent_singleton: Optional[ContractReviewAgent] = None
_tenant_agent_singletons: OrderedDict[str, ContractReviewAgent] = OrderedDict()
_store_lock = RLock()
_agent_cache_lock = RLock()

# 测试覆盖(非 None 时优先返回,覆盖生产单例)
_store_override = None
_agent_override: Optional[ContractReviewAgent] = None


def get_settings() -> Settings:
    return settings


def _build_store():
    """按配置选择持久化后端:有 DATABASE_URL 用 Postgres,否则文件 store。"""
    if settings.database_url:
        from app.postgres_store import PostgresStore

        return PostgresStore(
            settings.database_url,
            pool_min_size=settings.database_pool_min_size,
            pool_max_size=settings.database_pool_max_size,
            pool_timeout=settings.database_pool_timeout,
        )
    return JsonReportStore(settings.report_store_dir)


def get_store():
    global _store_singleton
    with _store_lock:
        if _store_override is not None:
            return _store_override
        if _store_singleton is None:
            _store_singleton = _build_store()
        return _store_singleton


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


def close_store() -> None:
    global _store_singleton
    with _store_lock:
        store = _store_singleton
        _store_singleton = None
    try:
        if store is not None and hasattr(store, "close"):
            store.close()
    finally:
        _clear_agent_cache()


def get_agent() -> ContractReviewAgent:
    if _agent_override is not None:
        return _agent_override
    global _agent_singleton
    with _agent_cache_lock:
        if _agent_singleton is None:
            _agent_singleton = _tenant_agent_singletons.get("default")
            if _agent_singleton is None:
                _agent_singleton = ContractReviewAgent()
                _tenant_agent_singletons["default"] = _agent_singleton
        return _agent_singleton


def get_tenant_agent(
    actor: ActorContext = Depends(get_actor_context),
) -> ContractReviewAgent:
    """Return the isolated mutable Agent instance for an authenticated tenant."""
    return get_agent_for_tenant(_authenticated_tenant_id(actor))


def get_agent_for_tenant(tenant_id: str) -> ContractReviewAgent:
    """Return a cached Agent for trusted non-HTTP tenant schedulers."""
    if _agent_override is not None:
        return _agent_override
    tenant_id = tenant_id.strip() if isinstance(tenant_id, str) else ""
    if not tenant_id:
        raise RuntimeError("tenant_id must be a non-empty string")
    if tenant_id == "default":
        return get_agent()
    with _agent_cache_lock:
        agent = _tenant_agent_singletons.get(tenant_id)
        if agent is None:
            agent = ContractReviewAgent(tenant_id=tenant_id)
            _tenant_agent_singletons[tenant_id] = agent
            _evict_tenant_agents()
        else:
            _tenant_agent_singletons.move_to_end(tenant_id)
        return agent


def _evict_tenant_agents() -> None:
    non_default = [key for key in _tenant_agent_singletons if key != "default"]
    while len(non_default) > settings.agent_cache_max_tenants:
        oldest = non_default.pop(0)
        _tenant_agent_singletons.pop(oldest, None)


def _authenticated_tenant_id(actor: ActorContext) -> str:
    tenant_id = getattr(actor, "tenant_id", None)
    normalized = tenant_id.strip() if isinstance(tenant_id, str) else ""
    if not normalized:
        raise RuntimeError("Authenticated ActorContext must contain a tenant_id")
    return normalized


def _clear_agent_cache() -> None:
    global _agent_singleton
    with _agent_cache_lock:
        _agent_singleton = None
        _tenant_agent_singletons.clear()


# --------------------------------------------------------------------------- #
# 测试接缝
# --------------------------------------------------------------------------- #
def set_store_override(store) -> None:
    global _store_override
    with _store_lock:
        _store_override = store


def set_agent_override(agent: Optional[ContractReviewAgent]) -> None:
    global _agent_override
    with _agent_cache_lock:
        _agent_override = agent
        _clear_agent_cache()


def reset_overrides() -> None:
    global _store_override, _agent_override
    with _store_lock:
        _store_override = None
    with _agent_cache_lock:
        _agent_override = None
        _clear_agent_cache()

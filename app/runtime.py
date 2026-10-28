"""Process-local resources shared by HTTP, workers and application services."""
from __future__ import annotations

from collections import OrderedDict
from threading import RLock
from typing import Optional, cast

from app.agent import ContractReviewAgent
from app.config import Settings, settings
from app.storage import JsonReportStore
from app.ports.views import StoreWithViews

_store_singleton: StoreWithViews | None = None
_agent_singleton: Optional[ContractReviewAgent] = None
_tenant_agent_singletons: OrderedDict[str, ContractReviewAgent] = OrderedDict()
_store_lock = RLock()
_agent_cache_lock = RLock()
_store_override: StoreWithViews | None = None
_agent_override: Optional[ContractReviewAgent] = None


def get_settings() -> Settings:
    return settings


def _build_store() -> StoreWithViews:
    """按配置选择持久化后端:有 DATABASE_URL 用 Postgres,否则文件 store。"""
    if settings.database_url:
        from app.postgres_store import PostgresStore

        return cast(StoreWithViews, PostgresStore(
            settings.database_url,
            pool_min_size=settings.database_pool_min_size,
            pool_max_size=settings.database_pool_max_size,
            pool_timeout=settings.database_pool_timeout,
        ))
    return cast(StoreWithViews, JsonReportStore(settings.report_store_dir))


def get_store() -> StoreWithViews:
    global _store_singleton
    with _store_lock:
        if _store_override is not None:
            return _store_override
        if _store_singleton is None:
            _store_singleton = _build_store()
        return _store_singleton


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


def _clear_agent_cache() -> None:
    global _agent_singleton
    with _agent_cache_lock:
        _agent_singleton = None
        _tenant_agent_singletons.clear()


def set_store_override(store: StoreWithViews | None) -> None:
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

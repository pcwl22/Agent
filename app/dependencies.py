"""依赖注入接缝 —— 把全局单例(store / agent / settings)收敛到可注入的工厂。

为什么需要:
    原先 api.py 在模块导入期直接 `_STORE = PostgresStore(...)` / `_agent = ...`,
    测试无法替换,只能依赖真实 Postgres(`127.0.0.1:5432`)。这里提供:
      - get_store() / get_agent() / get_settings() 惰性单例工厂(生产路径)
      - set_store_override() / set_agent_override() 测试接缝(覆盖后所有调用方一致生效)
    路由用 `Depends(get_store)`;api.py 内部 helper 直接调用 get_store()。
    两条路径共享同一 override 变量,故测试注入对二者都生效。
"""
from __future__ import annotations

from typing import Optional

from app.agent import ContractReviewAgent
from app.config import Settings, settings
from app.storage import JsonReportStore

# 惰性构建的单例(首次访问时创建,避免导入期副作用)
_store_singleton = None
_agent_singleton: Optional[ContractReviewAgent] = None

# 测试覆盖(非 None 时优先返回,覆盖生产单例)
_store_override = None
_agent_override: Optional[ContractReviewAgent] = None


def get_settings() -> Settings:
    return settings


def _build_store():
    """按配置选择持久化后端:有 DATABASE_URL 用 Postgres,否则文件 store。"""
    if settings.database_url:
        from app.postgres_store import PostgresStore

        return PostgresStore(settings.database_url)
    return JsonReportStore(settings.report_store_dir)


def get_store():
    if _store_override is not None:
        return _store_override
    global _store_singleton
    if _store_singleton is None:
        _store_singleton = _build_store()
    return _store_singleton


def get_agent() -> ContractReviewAgent:
    if _agent_override is not None:
        return _agent_override
    global _agent_singleton
    if _agent_singleton is None:
        _agent_singleton = ContractReviewAgent()
    return _agent_singleton


# --------------------------------------------------------------------------- #
# 测试接缝
# --------------------------------------------------------------------------- #
def set_store_override(store) -> None:
    global _store_override
    _store_override = store


def set_agent_override(agent: Optional[ContractReviewAgent]) -> None:
    global _agent_override
    _agent_override = agent


def reset_overrides() -> None:
    global _store_override, _agent_override
    _store_override = None
    _agent_override = None

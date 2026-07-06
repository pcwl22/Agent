"""pytest 全局夹具。

关键:把 store 依赖覆盖为内存实现,让 API 测试无需真实 Postgres
(`127.0.0.1:5432`)即可覆盖报告/任务/审计全链路。每个测试拿到干净的 InMemoryStore,
测试间互不串状态;结束后清除覆盖。

Agent(规则引擎 + LLM)保持真实实例:无 API key 时 LLM 自动降级,只跑规则引擎,
这正是既有测试的假设。
"""
from __future__ import annotations

import pytest

from app import dependencies
from app.storage import InMemoryStore


@pytest.fixture(autouse=True)
def inmemory_store():
    dependencies.set_store_override(InMemoryStore())
    try:
        yield
    finally:
        dependencies.reset_overrides()

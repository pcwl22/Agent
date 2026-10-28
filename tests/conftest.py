"""pytest 全局夹具。

关键:把 store 依赖覆盖为内存实现,让 API 测试无需真实 Postgres
(`127.0.0.1:5432`)即可覆盖报告/任务/审计全链路。每个测试拿到干净的 InMemoryStore,
测试间互不串状态;结束后清除覆盖。

Agent(规则引擎 + LLM)保持真实实例:无 API key 时 LLM 自动降级,只跑规则引擎,
这正是既有测试的假设。
"""
from __future__ import annotations

import os
from pathlib import Path
import threading
from types import SimpleNamespace

from dotenv import dotenv_values

from scripts.database_safety import test_database_matches_deployment


_ROOT = Path(__file__).resolve().parent.parent
_TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "")
_DEPLOYMENT_DATABASE_URL = str(
    dotenv_values(_ROOT / ".env").get("DATABASE_URL") or ""
)
if test_database_matches_deployment(_TEST_DATABASE_URL, _DEPLOYMENT_DATABASE_URL):
    raise RuntimeError(
        "TEST_DATABASE_URL points to the deployment database; "
        "create and migrate an isolated temporary database before running integration tests"
    )

# Pytest must be hermetic even when the local deployment uses a production
# .env. Set process-level overrides before importing app.config, otherwise the
# singleton Settings instance inherits production auth/signing state and makes
# development-default tests order- and machine-dependent.
os.environ["APP_ENVIRONMENT"] = "development"
os.environ["APP_API_CREDENTIALS_JSON"] = ""
os.environ["APP_USERS_JSON"] = ""
os.environ["APP_SESSION_SECRET_FILE"] = ""
os.environ["RULE_ARTIFACT_SIGNING_KEY_ID"] = ""
os.environ["RULE_ARTIFACT_SIGNING_PRIVATE_KEY_BASE64"] = ""
os.environ["RULE_ARTIFACT_SIGNING_PUBLIC_KEY_BASE64"] = ""
os.environ["RULE_ARTIFACT_SIGNING_PRIVATE_KEY_FILE"] = ""
os.environ["RULE_ARTIFACT_SIGNING_PUBLIC_KEY_FILE"] = ""

import pytest  # noqa: E402

from app import dependencies  # noqa: E402
from app.config import settings  # noqa: E402
from app.storage import InMemoryStore  # noqa: E402


def pytest_addoption(parser):
    parser.addoption(
        "--allow-missing-postgres",
        action="store_true",
        help=(
            "允许仅运行单元/API 测试并跳过 PostgreSQL 集成测试；"
            "默认 pytest 要求显式提供隔离的 TEST_DATABASE_URL"
        ),
    )


def pytest_configure(config):
    if _TEST_DATABASE_URL or config.getoption("--allow-missing-postgres"):
        return
    raise pytest.UsageError(
        "TEST_DATABASE_URL 未配置。完整测试必须使用隔离 PostgreSQL；"
        "仅运行单元/API 测试请显式添加 --allow-missing-postgres。"
    )


@pytest.fixture(autouse=True)
def inmemory_store(monkeypatch):
    # 单元/API 回归测试默认禁止访问真实 LLM。需要真实模型的测试必须显式
    # 配置并使用独立的集成测试标记，避免开发机环境变量导致外部调用和费用。
    monkeypatch.setattr(settings, "deepseek_api_key", "")
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "rag_enabled", False)
    monkeypatch.setattr(settings, "rag_llm_enabled", False)
    monkeypatch.setattr(settings, "embedding_api_key", "")
    # 外部企业凭证不能改变默认单元测试的鉴权前提；需要鉴权的测试显式配置。
    monkeypatch.setattr(settings, "app_api_credentials_json", "")
    monkeypatch.setattr(settings, "app_users_json", "")
    monkeypatch.setattr(settings, "app_session_secret_file", "")
    dependencies.set_agent_override(None)
    dependencies.set_store_override(InMemoryStore())
    try:
        yield
    finally:
        dependencies.reset_overrides()
        dependencies.set_agent_override(None)


@pytest.fixture(autouse=True)
def isolated_inline_retry_timers(monkeypatch):
    """Keep real retry timers from firing against another test's monkeypatches."""
    from app.services import job_execution

    timers = []

    def tracked_timer(*args, **kwargs):
        timer = threading.Timer(*args, **kwargs)
        timers.append(timer)
        return timer

    # Patch only this module's dependency, not the process-wide threading module.
    monkeypatch.setattr(job_execution, "threading", SimpleNamespace(Timer=tracked_timer))
    yield
    for timer in timers:
        timer.cancel()
        if timer.ident is not None:
            timer.join(timeout=1)

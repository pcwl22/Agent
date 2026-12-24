from __future__ import annotations

import json
from pathlib import Path

from app.auth import build_password_hash
from app.config import Settings
from scripts import run_local_demo


def test_demo_settings_keep_login_identity_and_isolate_deployment_resources(monkeypatch, tmp_path):
    users = json.dumps([{
        "username": "demo-reviewer", "actor_id": "demo-reviewer", "tenant_id": "default",
        "roles": ["contract_reviewer"], "scopes": ["contract:review"],
        "password_hash": build_password_hash("test-only-password"),
    }])
    base = {
        "APP_ENVIRONMENT": "production", "DATABASE_URL": "postgresql://unused/deployment",
        "JOB_RUN_INLINE": "false", "APP_USERS_JSON": users,
        "APP_SESSION_SECRET_FILE": str(tmp_path / "existing-session-secret"),
        "LLM_API_KEY": "unused-test-key", "RAG_ENABLED": "true", "REDIS_URL": "redis://unused",
    }
    env = run_local_demo.demo_environment(base, tmp_path / "demo/reports", 4173)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    settings = Settings(_env_file=None)
    settings.validate_security()
    assert settings.app_environment == "development"
    assert settings.job_run_inline and not settings.database_url
    assert not settings.effective_llm_api_key and not settings.rag_enabled and not settings.redis_url
    assert settings.users[0].actor_id == "demo-reviewer"
    assert settings.app_session_secret_file == base["APP_SESSION_SECRET_FILE"]
    assert Path(settings.report_store_dir) == tmp_path / "demo/reports"
    assert settings.cors_origins == ["http://localhost:4173", "http://127.0.0.1:4173"]
    assert base["APP_ENVIRONMENT"] == "production"
    assert base["DATABASE_URL"] == "postgresql://unused/deployment"


def test_demo_launcher_does_not_rewrite_env_and_binds_only_loopback(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    original = "APP_ENVIRONMENT=production\nDATABASE_URL=postgresql://unused/deployment\n"
    env_file.write_text(original, encoding="utf-8")
    monkeypatch.setattr(run_local_demo, "ROOT", tmp_path)
    monkeypatch.setattr(run_local_demo.sys, "argv", ["run_local_demo", "--port", "18091"])
    calls = []

    def launch(command, *, cwd, env):
        calls.append(command)
        assert cwd == tmp_path
        assert command[command.index("--host") + 1] == "127.0.0.1"
        assert command[command.index("--port") + 1] == "18091"
        assert env["APP_ENVIRONMENT"] == "development"
        assert env["DATABASE_URL"] == ""
        return 0

    monkeypatch.setattr(run_local_demo.subprocess, "call", launch)
    assert run_local_demo.main() == 0
    assert len(calls) == 1
    assert env_file.read_text(encoding="utf-8") == original

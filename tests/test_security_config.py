"""Production security configuration regression tests."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml

from app.config import Settings


ROOT = Path(__file__).resolve().parent.parent


def test_compose_requires_database_password_and_binds_services_to_loopback():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")

    assert "POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?" in compose
    assert '${POSTGRES_HOST_BIND:-127.0.0.1}:5432:5432' in compose
    assert '${BACKEND_HOST_BIND:-127.0.0.1}:18080:18080' in compose
    assert '${FRONTEND_HOST_BIND:-127.0.0.1}:5173:80' in compose
    assert "FRONTEND_HOST_BIND=127.0.0.1" in env_example
    assert "postgresql://contract_agent:contract_agent@postgres" not in compose


def test_ci_runs_rule_only_real_user_workflow_with_two_generated_credentials():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    parsed = yaml.safe_load(workflow)

    assert "real-user-workflow" in parsed["jobs"]
    assert "real-user-workflow:" in workflow
    assert "USER_SIM_API_KEY" in workflow
    assert "USER_SIM_CHECKER_API_KEY" in workflow
    assert 'USER_SIM_RUN_REVIEW: "1"' in workflow
    assert "real-user-simulation.spec.ts" in workflow


def test_production_requires_api_key():
    config = Settings(
        app_environment="production",
        app_api_key="",
        app_api_credentials_json="",
    )

    with pytest.raises(RuntimeError, match="APP_API_KEY"):
        config.validate_security()


def _valid_credential(**overrides) -> dict:
    value = {
        "credential_id": "automation-prod",
        "actor_id": "automation-1",
        "tenant_id": "tenant-a",
        "roles": ["automation"],
        "scopes": ["iteration:evaluate"],
        "key_sha256": hashlib.sha256(b"secret").hexdigest(),
        "expires_at": None,
        "revoked": False,
    }
    value.update(overrides)
    return value


def test_production_accepts_hashed_credentials_without_legacy_key():
    config = Settings(
        app_environment="production",
        app_api_key="",
        app_api_credentials_json=json.dumps([_valid_credential()]),
        database_url="postgresql://prod-db/contract_agent",
    )

    config.validate_security()
    assert config.api_credentials[0].tenant_id == "tenant-a"


def test_production_non_default_tenant_credentials_require_database():
    # 无 DATABASE_URL 时落到本地 JSON store:所有租户共享同一目录、无 RLS、
    # 无审计链。生产环境签发了非 default 租户凭证却不配 DB,直接拒绝启动。
    config = Settings(
        app_environment="production",
        app_api_key="",
        app_api_credentials_json=json.dumps([_valid_credential()]),
        database_url="",
    )

    with pytest.raises(RuntimeError, match="DATABASE_URL.*tenant-a"):
        config.validate_security()


def test_production_default_tenant_only_still_runs_without_database():
    config = Settings(
        app_environment="production",
        app_api_key="",
        app_api_credentials_json=json.dumps([_valid_credential(tenant_id="default")]),
        database_url="",
    )

    config.validate_security()


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([{**_valid_credential(), "key": "plaintext-secret"}], "plaintext|明文|extra"),
        ([_valid_credential(key_sha256="not-a-sha256")], "SHA-256"),
        ([_valid_credential(expires_at="2027-01-01T00:00:00")], "timezone|时区"),
        (
            [
                _valid_credential(),
                _valid_credential(actor_id="automation-2", tenant_id="tenant-b"),
            ],
            "credential_id|凭证 ID",
        ),
        (
            [
                _valid_credential(),
                _valid_credential(
                    credential_id="automation-2",
                    actor_id="automation-2",
                    tenant_id="tenant-b",
                ),
            ],
            "key_sha256|摘要",
        ),
    ],
)
def test_invalid_hashed_credential_config_is_rejected(payload, message):
    config = Settings(
        app_environment="production",
        app_api_key="",
        app_api_credentials_json=json.dumps(payload),
    )

    with pytest.raises(RuntimeError, match=message):
        config.validate_security()


def test_invalid_credentials_json_is_rejected_in_production():
    config = Settings(
        app_environment="production",
        app_api_key="",
        app_api_credentials_json="not-json",
    )

    with pytest.raises(RuntimeError, match="APP_API_CREDENTIALS_JSON"):
        config.validate_security()


def test_production_rejects_wildcard_cors():
    config = Settings(
        app_environment="production",
        app_api_key="secret",
        cors_allow_origins="*",
    )

    with pytest.raises(RuntimeError, match="Wildcard CORS"):
        config.validate_security()


def test_csv_security_settings_are_normalized():
    config = Settings(
        cors_allow_origins="https://a.example, https://b.example",
        trusted_hosts="api.example, localhost",
        worker_tenant_ids="default, tenant-a,default",
    )

    assert config.cors_origins == ["https://a.example", "https://b.example"]
    assert config.allowed_hosts == ["api.example", "localhost"]
    assert config.worker_tenants == ["default", "tenant-a"]


def test_worker_tenant_ids_default_and_empty_fail_closed():
    assert Settings().worker_tenants == ["default"]

    config = Settings(worker_tenant_ids=" , ")
    with pytest.raises(RuntimeError, match="WORKER_TENANT_IDS"):
        config.validate_security()


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("[]", "JSON object"),
        ('{"tenant-a":"redact"}', "allow_raw or deny"),
        ("not-json", "valid JSON"),
    ],
)
def test_invalid_llm_tenant_policies_fail_closed(value, message):
    config = Settings(llm_tenant_policies_json=value)

    with pytest.raises(RuntimeError, match=message):
        config.validate_security()


def test_negative_llm_cache_capacity_is_rejected():
    with pytest.raises(RuntimeError, match="LLM_CACHE_MAX_ENTRIES"):
        Settings(llm_cache_max_entries=-1).validate_security()


@pytest.mark.parametrize(
    ("field", "error_name"),
    [
        ("llm_max_concurrency", "LLM_MAX_CONCURRENCY"),
        ("llm_global_max_concurrency", "LLM_GLOBAL_MAX_CONCURRENCY"),
        ("llm_tenant_max_concurrency", "LLM_TENANT_MAX_CONCURRENCY"),
    ],
)
def test_llm_concurrency_limits_must_be_positive(field, error_name):
    with pytest.raises(RuntimeError, match=error_name):
        Settings(**{field: 0}).validate_security()


def test_invalid_tenant_agent_cache_capacity_is_rejected():
    with pytest.raises(RuntimeError, match="AGENT_CACHE_MAX_TENANTS"):
        Settings(agent_cache_max_tenants=0).validate_security()


def test_dead_letter_retention_must_be_positive():
    with pytest.raises(RuntimeError, match="JOB_DEAD_LETTER_RETENTION_DAYS"):
        Settings(job_dead_letter_retention_days=0).validate_security()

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
    assert '${POSTGRES_HOST_BIND:-127.0.0.1}:${POSTGRES_HOST_PORT:-5432}:5432' in compose
    assert (
        '${BACKEND_HOST_BIND:-127.0.0.1}:${BACKEND_HOST_PORT:-18081}:18080'
        in compose
    )
    assert '${FRONTEND_HOST_BIND:-127.0.0.1}:5173:8080' in compose
    assert "BACKEND_HOST_PORT=18081" in env_example
    assert "FRONTEND_HOST_BIND=127.0.0.1" in env_example
    assert "POSTGRES_HOST_PORT=5432" in env_example
    assert "postgresql://contract_agent:contract_agent@postgres" not in compose


def test_backend_and_frontend_images_run_as_non_root_users():
    backend_dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    frontend_dockerfile = (ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    nginx_config = (ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")

    assert "USER contract-agent" in backend_dockerfile
    assert "USER nginx" in frontend_dockerfile
    assert "EXPOSE 8080" in frontend_dockerfile
    assert "listen 8080;" in nginx_config


def test_nginx_applies_login_throttling_and_security_headers():
    nginx_config = (ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")

    assert "limit_req_zone" in nginx_config
    assert "location = /api/auth/login" in nginx_config
    assert "X-Content-Type-Options" in nginx_config
    assert "X-Frame-Options" in nginx_config
    assert "Referrer-Policy" in nginx_config
    assert "Content-Security-Policy \"" in nginx_config
    assert "Content-Security-Policy-Report-Only" not in nginx_config
    assert "location = /api/metrics" in nginx_config
    assert "return 404;" in nginx_config


def test_compose_defaults_to_durable_worker_and_forwards_runtime_tuning():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")

    assert "JOB_RUN_INLINE: ${JOB_RUN_INLINE:-false}" in compose
    assert 'profiles: ["worker"]' not in compose
    for name in (
        "LLM_CACHE_MAX_ENTRIES",
        "AGENT_CACHE_MAX_TENANTS",
        "LLM_MAX_RETRIES",
        "LLM_TRANSPORT_RETRIES",
        "LLM_TIMEOUT",
        "JOB_RETRY_BASE_SECONDS",
        "JOB_RETRY_MAX_SECONDS",
        "JOB_RETRY_JITTER_RATIO",
        "LOG_LEVEL",
        "MAX_UPLOAD_MB",
    ):
        assert f"{name}: ${{{name}:-" in compose


def test_compose_separates_migration_owner_from_runtime_database_login():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")

    assert "  migrate:" in compose
    assert "  volume-init:" in compose
    assert compose.count("postgresql://contract_agent:${POSTGRES_PASSWORD:?") == 1
    assert "python -m alembic upgrade head" in compose
    assert "python -m scripts.runtime_database provision" in compose
    assert compose.count('"scripts.runtime_database", "exec"') == 2
    assert "condition: service_completed_successfully" in compose
    assert 'user: "0:0"' in compose
    assert "chown -R 10001:10001 /app/data" in compose


def test_production_rejects_inline_job_execution():
    config = Settings(
        app_environment="production",
        app_api_key="secret",
        database_url="postgresql://prod-db/contract_agent",
        job_run_inline=True,
    )

    with pytest.raises(RuntimeError, match="JOB_RUN_INLINE"):
        config.validate_security()


def test_local_store_rejects_multiple_configured_tenants():
    config = Settings(
        app_environment="development",
        app_api_credentials_json=json.dumps([_valid_credential(tenant_id="tenant-a")]),
        worker_tenant_ids="default",
        database_url="",
    )

    with pytest.raises(RuntimeError, match="multiple tenants"):
        config.validate_security()


def test_ci_runs_password_authenticated_real_user_and_layout_workflows():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    playwright = (ROOT / "frontend" / "playwright.config.ts").read_text(encoding="utf-8")
    real_user = (ROOT / "frontend" / "e2e" / "real-user-simulation.spec.ts").read_text(
        encoding="utf-8"
    )
    real_layout = (ROOT / "frontend" / "e2e" / "real-layout-audit.spec.ts").read_text(
        encoding="utf-8"
    )
    parsed = yaml.safe_load(workflow)

    assert "real-user-workflow" in parsed["jobs"]
    assert "real-user-workflow:" in workflow
    assert "APP_USERS_JSON" in workflow
    assert "APP_SESSION_SECRET_FILE" in workflow
    assert "USER_SIM_MAKER_PASSWORD" in workflow
    assert "USER_SIM_CHECKER_PASSWORD" in workflow
    assert "USER_SIM_ADMIN_PASSWORD" in workflow
    assert "USER_SIM_API_KEY" not in workflow
    assert "USER_SIM_CHECKER_API_KEY" not in workflow
    assert 'USER_SIM_RUN_REVIEW: "1"' in workflow
    assert 'USER_SIM_ENABLED: "1"' in workflow
    assert "real-user-simulation.spec.ts" in workflow
    assert "real-layout-audit.spec.ts" in workflow
    assert "USER_SIM_ENABLED" in playwright
    mask_block = workflow[workflow.index("for secret in ("):workflow.index("with open(os.environ[\"GITHUB_ENV\"]", workflow.index("for secret in ("))]
    assert "::add-mask::" in mask_block
    assert "maker_password" in mask_block
    assert "checker_password" in mask_block
    assert "admin_password" in mask_block
    assert "json.dumps(users" in mask_block
    assert "realUserSpecRequested" in playwright
    assert "test.skip" not in real_user
    assert "test.skip" not in real_layout


def test_log_format_rejects_unknown_values():
    with pytest.raises(RuntimeError, match="LOG_FORMAT"):
        Settings(log_format="xml").validate_security()


@pytest.mark.parametrize("timeout", [0, -1])
def test_database_query_timeout_must_be_positive(timeout):
    with pytest.raises(RuntimeError, match="DATABASE_QUERY_TIMEOUT_SECONDS"):
        Settings(database_query_timeout_seconds=timeout).validate_security()


def test_worker_empty_batches_use_debug_logging():
    worker = (ROOT / "app" / "worker.py").read_text(encoding="utf-8")
    assert "log_method = logger.info if processed else logger.debug" in worker


def test_development_test_dependencies_include_starlette_testclient_backend():
    requirements = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "httpx2==2.7.0" in requirements


def test_frontend_runtime_upload_limit_and_rule_page_errors_are_wired():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    dockerfile = (ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    nginx = (ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    # Governance views delegate state and pagination actions to the Pinia store.
    library_tab = (ROOT / "frontend" / "src" / "components" / "governance" / "RuleLibraryTab.vue").read_text(
        encoding="utf-8"
    )
    candidates_tab = (
        ROOT / "frontend" / "src" / "components" / "governance" / "RuleCandidatesTab.vue"
    ).read_text(encoding="utf-8")
    samples_tab = (ROOT / "frontend" / "src" / "components" / "governance" / "RealSamplesTab.vue").read_text(
        encoding="utf-8"
    )
    governance_store = (ROOT / "frontend" / "src" / "stores" / "governance.ts").read_text(
        encoding="utf-8"
    )

    assert "MAX_UPLOAD_MB: ${MAX_UPLOAD_MB:-10}" in compose
    assert "/etc/nginx/templates/default.conf.template" in dockerfile
    assert "client_max_body_size ${MAX_UPLOAD_MB}m;" in nginx
    assert '@click="gov.loadRuleVersions(true)"' in library_tab
    assert 'v-if="gov.ruleVersionError"' in library_tab
    assert 'v-if="gov.ruleEditError"' in library_tab
    assert '@click="gov.loadRuleCandidates(true)"' in candidates_tab
    assert 'v-if="gov.candidateError"' in candidates_tab
    assert '@click="gov.loadRealSamples(true)"' in samples_tab
    assert 'v-if="gov.realSampleError"' in samples_tab
    assert "async function loadRuleVersions" in governance_store
    assert "async function loadRuleCandidates" in governance_store
    assert "async function loadRealSamples" in governance_store


def test_production_requires_user_or_api_credential():
    config = Settings(
        app_environment="production",
        app_api_key="",
        app_api_credentials_json="",
        app_users_json="",
        job_run_inline=False,
        database_url="postgresql://prod-db/contract_agent",
    )

    with pytest.raises(RuntimeError, match="APP_USERS_JSON"):
        config.validate_security()


def test_production_accepts_login_users_with_session_secret_file(tmp_path: Path):
    secret_file = tmp_path / "session-secret"
    secret_file.write_bytes(b"s" * 48)
    user = {
        "username": "admin",
        "actor_id": "admin",
        "tenant_id": "default",
        "roles": ["system_admin"],
        "scopes": ["*"],
        "password_hash": (
            "pbkdf2_sha256:600000:dGVzdC1zYWx0:"
            "RvhR2W2DFHTc46V4P-hgddTtZZWfhzYqBmX1I3LmW4A"
        ),
        "enabled": True,
    }
    config = Settings(
        app_environment="production",
        app_users_json=json.dumps([user]),
        app_session_secret_file=str(secret_file),
        database_url="postgresql://prod-db/contract_agent",
        job_run_inline=False,
    )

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
        job_run_inline=False,
    )

    config.validate_security()
    assert config.api_credentials[0].tenant_id == "tenant-a"


def test_legacy_api_key_cannot_duplicate_hashed_credential():
    config = Settings(
        app_environment="production",
        app_api_key="same-secret",
        app_api_credentials_json=json.dumps(
            [_valid_credential(key_sha256=hashlib.sha256(b"same-secret").hexdigest())]
        ),
        database_url="postgresql://prod-db/contract_agent",
        job_run_inline=False,
    )

    with pytest.raises(RuntimeError, match="must not duplicate"):
        config.validate_security()


def test_production_non_default_tenant_credentials_require_database():
    # JSON store 无 RLS、审计链和跨进程一致性，生产环境一律拒绝使用。
    config = Settings(
        app_environment="production",
        app_api_key="",
        app_api_credentials_json=json.dumps([_valid_credential()]),
        database_url="",
        job_run_inline=False,
    )

    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        config.validate_security()


def test_production_default_tenant_also_requires_database():
    config = Settings(
        app_environment="production",
        app_api_key="",
        app_api_credentials_json=json.dumps([_valid_credential(tenant_id="default")]),
        database_url="",
        job_run_inline=False,
    )

    with pytest.raises(RuntimeError, match="DATABASE_URL"):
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


@pytest.mark.parametrize("options, name", [
    ({"job_tenant_max_inflight": -1}, "JOB_TENANT_MAX_INFLIGHT"),
    ({"job_admission_retry_after_seconds": 0}, "JOB_ADMISSION_RETRY_AFTER_SECONDS"),
])
def test_async_admission_configuration_is_validated(options, name):
    with pytest.raises(RuntimeError, match=name):
        Settings(**options).validate_security()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("max_pdf_pages", 0, "MAX_PDF_PAGES"),
        ("pdf_parse_timeout_seconds", 0, "PDF_PARSE_TIMEOUT_SECONDS"),
        ("max_extracted_chars", 0, "MAX_EXTRACTED_CHARS"),
        ("max_contract_clauses", 0, "MAX_CONTRACT_CLAUSES"),
        ("llm_max_review_clauses", -1, "LLM_MAX_REVIEW_CLAUSES"),
        ("max_docx_compression_ratio", 0, "MAX_DOCX_COMPRESSION_RATIO"),
    ],
)
def test_contract_resource_budgets_are_validated(field, value, message):
    with pytest.raises(RuntimeError, match=message):
        Settings(**{field: value}).validate_security()

"""应用配置:从环境变量加载,集中管理。"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict


_SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")
_CREDENTIAL_FIELDS = frozenset(
    {
        "credential_id",
        "actor_id",
        "tenant_id",
        "roles",
        "scopes",
        "key_sha256",
        "expires_at",
        "revoked",
    }
)
_CREDENTIAL_REQUIRED_FIELDS = frozenset(
    {"credential_id", "actor_id", "tenant_id", "roles", "scopes", "key_sha256"}
)
_USER_FIELDS = frozenset(
    {"username", "actor_id", "tenant_id", "roles", "scopes", "password_hash", "enabled"}
)
_USER_REQUIRED_FIELDS = frozenset(
    {"username", "actor_id", "tenant_id", "roles", "scopes", "password_hash"}
)
_PASSWORD_HASH_PATTERN = re.compile(r"^pbkdf2_sha256:\d+:[A-Za-z0-9_-]+:[A-Za-z0-9_-]+$")


@dataclass(frozen=True, slots=True)
class ApiCredential:
    """Validated API credential metadata; the plaintext secret is never stored."""

    credential_id: str
    actor_id: str
    tenant_id: str
    roles: frozenset[str]
    scopes: frozenset[str]
    key_sha256: str
    expires_at: datetime | None
    revoked: bool


@dataclass(frozen=True, slots=True)
class UserAccount:
    """Login metadata; password_hash is a PBKDF2 digest, never plaintext."""

    username: str
    actor_id: str
    tenant_id: str
    roles: frozenset[str]
    scopes: frozenset[str]
    password_hash: str
    enabled: bool


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # LLM (DeepSeek, OpenAI 兼容)
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = ""
    embedding_api_key: str = ""
    embedding_base_url: str = ""
    embedding_model: str = ""
    milvus_uri: str = ""
    milvus_token: str = ""
    rag_enabled: bool = False
    rag_llm_enabled: bool = False
    rag_collection_name: str = "contract_knowledge"
    rag_top_k: int = 3
    rag_max_clauses: int = 50
    redis_url: str = ""
    ocr_enabled: bool = False
    ocr_timeout_seconds: int = 120

    # App
    log_level: str = "INFO"
    log_format: str = "text"
    max_upload_mb: int = 10
    max_pdf_pages: int = 300
    pdf_parse_timeout_seconds: int = 30
    parser_memory_limit_mb: int = 512
    parser_cpu_limit_seconds: int = 30
    max_extracted_chars: int = 1_000_000
    max_contract_clauses: int = 1000
    max_docx_compression_ratio: float = 100.0
    max_docx_entries: int = 10_000
    max_manual_findings_per_report: int = 500
    max_modification_history_entries: int = 500
    max_report_serialized_bytes: int = 20 * 1024 * 1024
    llm_max_retries: int = 2
    llm_timeout: int = 90
    llm_max_output_tokens: int = 4096
    clause_llm_classify_enabled: bool = False
    llm_transport_retries: int = 2  # SDK 层瞬态重试(连接/408/429/5xx),与 JSON 校验重试独立
    llm_max_concurrency: int = 4  # LLM 逐条款审查的并发上限(I/O 密集,线程池)
    llm_global_max_concurrency: int = 16  # 单进程内所有租户共享的 LLM 调用上限
    llm_tenant_max_concurrency: int = 8  # 单进程内同一租户的 LLM 调用上限
    llm_max_review_clauses: int = 200
    llm_cache_max_entries: int = 1024
    # 同步审查的进程内并发上限；0 表示不限制（生产不建议）。
    # 超限时 API 返回 429 + Retry-After，而不是让请求无限排队。
    review_max_concurrency: int = 4
    llm_cache_ttl_seconds: int = 3600
    llm_tenant_policies_json: str = ""
    agent_cache_max_tenants: int = 128
    app_api_key: str = ""
    app_api_credentials_json: str = ""
    app_users_json: str = ""
    app_session_secret_file: str = ""
    app_session_ttl_seconds: int = 28_800
    login_rate_limit_failures: int = 8
    login_rate_limit_ip_failures: int = 32
    login_rate_limit_window_seconds: int = 60
    login_rate_limit_block_seconds: int = 60
    app_environment: str = "development"
    cors_allow_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    trusted_hosts: str = "localhost,127.0.0.1,testserver"
    # Only these proxy peers may supply X-Forwarded-For. The Compose default
    # covers the private Docker network; production should narrow it to the
    # actual reverse-proxy network.
    trusted_proxy_networks: str = "127.0.0.1/32,::1/128"
    readiness_cache_seconds: int = 10
    report_store_dir: str = "data/reports"
    contract_store_dir: str = "data/contracts"
    database_url: str = ""
    database_pool_min_size: int = 2
    database_pool_max_size: int = 20
    database_pool_timeout: float = 10.0
    database_query_timeout_seconds: int = 30  # 单次查询超时保护
    job_lease_seconds: int = 300
    job_run_inline: bool = True
    worker_tenant_ids: str = "default"
    worker_metrics_port: int = 0
    worker_metrics_bind: str = "127.0.0.1"
    job_max_attempts: int = 3
    # Per-tenant persisted queued + running limit; 0 preserves unrestricted admission.
    job_tenant_max_inflight: int = 0
    job_admission_retry_after_seconds: int = 5
    job_retry_base_seconds: float = 5.0
    job_retry_max_seconds: float = 300.0
    job_retry_jitter_ratio: float = 0.2
    job_dead_letter_retention_days: int = 30
    iteration_auto_promote_enabled: bool = False
    rule_artifact_signing_key_id: str = ""
    rule_artifact_signing_private_key_base64: str = ""
    rule_artifact_signing_public_key_base64: str = ""
    rule_artifact_signing_private_key_file: str = ""
    rule_artifact_signing_public_key_file: str = ""

    @property
    def effective_llm_api_key(self) -> str:
        key = (self.llm_api_key or self.deepseek_api_key).strip()
        return "" if key.startswith("sk-your-") else key

    @property
    def effective_llm_base_url(self) -> str:
        return self.llm_base_url.strip() or self.deepseek_base_url

    @property
    def effective_llm_model(self) -> str:
        return self.llm_model.strip() or self.deepseek_model

    @property
    def is_production(self) -> bool:
        return self.app_environment.strip().lower() in {"production", "prod"}

    @property
    def cors_origins(self) -> list[str]:
        return _split_csv(self.cors_allow_origins)

    @property
    def allowed_hosts(self) -> list[str]:
        return _split_csv(self.trusted_hosts)

    @property
    def api_credentials(self) -> tuple[ApiCredential, ...]:
        return _parse_api_credentials(self.app_api_credentials_json)

    @property
    def users(self) -> tuple[UserAccount, ...]:
        return _parse_users(self.app_users_json)

    @property
    def worker_tenants(self) -> list[str]:
        return list(dict.fromkeys(_split_csv(self.worker_tenant_ids)))

    @property
    def configured_tenant_ids(self) -> set[str]:
        """Return every tenant declared by credentials, users, or workers."""
        tenant_ids = set(self.worker_tenants)
        tenant_ids.update(item.tenant_id for item in self.api_credentials)
        tenant_ids.update(item.tenant_id for item in self.users)
        return {tenant_id.strip() for tenant_id in tenant_ids if tenant_id.strip()}

    @property
    def llm_tenant_policies(self) -> dict[str, str]:
        return _parse_llm_tenant_policies(self.llm_tenant_policies_json)

    def llm_policy_for_tenant(self, tenant_id: str) -> str:
        normalized = tenant_id.strip() if isinstance(tenant_id, str) else ""
        if not normalized:
            raise RuntimeError("tenant_id is required for external LLM policy")
        policies = self.llm_tenant_policies
        if normalized in policies:
            return policies[normalized]
        if "*" in policies:
            return policies["*"]
        return "deny" if self.is_production else "allow_raw"

    def validate_security(self) -> None:
        credentials = self.api_credentials
        users = self.users
        if self.app_api_key:
            legacy_digest = hashlib.sha256(self.app_api_key.encode("utf-8")).hexdigest()
            if any(credential.key_sha256 == legacy_digest for credential in credentials):
                raise RuntimeError(
                    "APP_API_KEY must not duplicate an APP_API_CREDENTIALS_JSON credential"
                )
        if self.log_format.strip().lower() not in {"text", "json"}:
            raise RuntimeError("LOG_FORMAT must be text or json")
        if self.is_production and not users and not self.app_api_key and not credentials:
            raise RuntimeError(
                "APP_USERS_JSON, APP_API_KEY, or APP_API_CREDENTIALS_JSON is required in production"
            )
        if self.app_session_ttl_seconds < 300:
            raise RuntimeError("APP_SESSION_TTL_SECONDS must be >= 300")
        if self.login_rate_limit_failures < 1:
            raise RuntimeError("LOGIN_RATE_LIMIT_FAILURES must be >= 1")
        if self.login_rate_limit_ip_failures < 1:
            raise RuntimeError("LOGIN_RATE_LIMIT_IP_FAILURES must be >= 1")
        if self.login_rate_limit_window_seconds < 1:
            raise RuntimeError("LOGIN_RATE_LIMIT_WINDOW_SECONDS must be >= 1")
        if self.login_rate_limit_block_seconds < 1:
            raise RuntimeError("LOGIN_RATE_LIMIT_BLOCK_SECONDS must be >= 1")
        if self.is_production and users and not self.app_session_secret_file:
            raise RuntimeError("APP_SESSION_SECRET_FILE is required when users are configured in production")
        if self.is_production and users:
            try:
                session_secret = Path(self.app_session_secret_file).read_bytes().strip()
            except OSError as exc:
                raise RuntimeError("APP_SESSION_SECRET_FILE must be readable in production") from exc
            if len(session_secret) < 32:
                raise RuntimeError("APP_SESSION_SECRET_FILE must contain at least 32 bytes")
        if self.is_production and "*" in self.cors_origins:
            raise RuntimeError("Wildcard CORS origins are forbidden in production")
        try:
            _parse_ip_networks(self.trusted_proxy_networks)
        except ValueError as exc:
            raise RuntimeError("TRUSTED_PROXY_NETWORKS contains an invalid network") from exc
        if self.database_pool_min_size < 0:
            raise RuntimeError("DATABASE_POOL_MIN_SIZE must be >= 0")
        if self.database_pool_max_size < max(1, self.database_pool_min_size):
            raise RuntimeError("DATABASE_POOL_MAX_SIZE must be >= DATABASE_POOL_MIN_SIZE")
        if self.database_query_timeout_seconds < 1:
            raise RuntimeError("DATABASE_QUERY_TIMEOUT_SECONDS must be >= 1")
        if self.readiness_cache_seconds < 0:
            raise RuntimeError("READINESS_CACHE_SECONDS must be >= 0")
        if self.job_max_attempts < 1:
            raise RuntimeError("JOB_MAX_ATTEMPTS must be >= 1")
        if self.job_tenant_max_inflight < 0:
            raise RuntimeError("JOB_TENANT_MAX_INFLIGHT must be >= 0")
        if self.job_admission_retry_after_seconds < 1:
            raise RuntimeError("JOB_ADMISSION_RETRY_AFTER_SECONDS must be >= 1")
        if not 0 <= self.worker_metrics_port <= 65_535:
            raise RuntimeError("WORKER_METRICS_PORT must be between 0 and 65535")
        if self.job_dead_letter_retention_days < 1:
            raise RuntimeError("JOB_DEAD_LETTER_RETENTION_DAYS must be >= 1")
        if self.llm_cache_max_entries < 0:
            raise RuntimeError("LLM_CACHE_MAX_ENTRIES must be >= 0")
        if self.llm_cache_ttl_seconds < 0:
            raise RuntimeError("LLM_CACHE_TTL_SECONDS must be >= 0")
        if self.llm_max_concurrency < 1:
            raise RuntimeError("LLM_MAX_CONCURRENCY must be >= 1")
        if self.llm_global_max_concurrency < 1:
            raise RuntimeError("LLM_GLOBAL_MAX_CONCURRENCY must be >= 1")
        if self.llm_tenant_max_concurrency < 1:
            raise RuntimeError("LLM_TENANT_MAX_CONCURRENCY must be >= 1")
        if self.llm_max_review_clauses < 0:
            raise RuntimeError("LLM_MAX_REVIEW_CLAUSES must be >= 0")
        if self.review_max_concurrency < 0:
            raise RuntimeError("REVIEW_MAX_CONCURRENCY must be >= 0")
        if not self.rag_collection_name.isidentifier():
            raise RuntimeError("RAG_COLLECTION_NAME must be an identifier")
        if self.rag_top_k < 1 or self.rag_top_k > 20:
            raise RuntimeError("RAG_TOP_K must be between 1 and 20")
        if self.rag_max_clauses < 0 or self.rag_max_clauses > 1000:
            raise RuntimeError("RAG_MAX_CLAUSES must be between 0 and 1000")
        if self.llm_max_output_tokens < 128:
            raise RuntimeError("LLM_MAX_OUTPUT_TOKENS must be >= 128")
        if self.max_pdf_pages < 1:
            raise RuntimeError("MAX_PDF_PAGES must be >= 1")
        if self.ocr_timeout_seconds < 1:
            raise RuntimeError("OCR_TIMEOUT_SECONDS must be >= 1")
        if self.pdf_parse_timeout_seconds < 1:
            raise RuntimeError("PDF_PARSE_TIMEOUT_SECONDS must be >= 1")
        if self.parser_memory_limit_mb < 64:
            raise RuntimeError("PARSER_MEMORY_LIMIT_MB must be >= 64")
        if self.parser_cpu_limit_seconds < 1:
            raise RuntimeError("PARSER_CPU_LIMIT_SECONDS must be >= 1")
        if self.max_extracted_chars < 1:
            raise RuntimeError("MAX_EXTRACTED_CHARS must be >= 1")
        if self.max_contract_clauses < 1:
            raise RuntimeError("MAX_CONTRACT_CLAUSES must be >= 1")
        if self.max_docx_compression_ratio <= 0:
            raise RuntimeError("MAX_DOCX_COMPRESSION_RATIO must be > 0")
        if self.max_manual_findings_per_report < 1:
            raise RuntimeError("MAX_MANUAL_FINDINGS_PER_REPORT must be >= 1")
        if self.max_modification_history_entries < 1:
            raise RuntimeError("MAX_MODIFICATION_HISTORY_ENTRIES must be >= 1")
        if self.max_report_serialized_bytes < 1024:
            raise RuntimeError("MAX_REPORT_SERIALIZED_BYTES must be >= 1024")
        if self.max_docx_entries < 1:
            raise RuntimeError("MAX_DOCX_ENTRIES must be >= 1")
        if self.agent_cache_max_tenants < 1:
            raise RuntimeError("AGENT_CACHE_MAX_TENANTS must be >= 1")
        self.llm_tenant_policies
        if not self.worker_tenants:
            raise RuntimeError("WORKER_TENANT_IDS must contain at least one tenant")
        if self.is_production and self.job_run_inline:
            raise RuntimeError(
                "JOB_RUN_INLINE=true is forbidden in production; run the durable worker"
            )
        if self.is_production and not self.job_run_inline and not self.database_url:
            raise RuntimeError("DATABASE_URL is required when JOB_RUN_INLINE=false in production")
        if self.is_production and not self.database_url:
            raise RuntimeError(
                "DATABASE_URL is required in production; JsonReportStore is development-only"
            )
        if not self.database_url and len(self.configured_tenant_ids) > 1:
            raise RuntimeError(
                "DATABASE_URL is required when multiple tenants are configured; "
                "local stores are single-tenant only"
            )


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


@lru_cache(maxsize=16)
def _parse_ip_networks(value: str) -> tuple[Any, ...]:
    import ipaddress

    return tuple(
        ipaddress.ip_network(item, strict=False)
        for item in _split_csv(value)
    )


def _parse_llm_tenant_policies(value: str) -> dict[str, str]:
    raw_value = value.strip()
    if not raw_value:
        return {}
    try:
        payload = json.loads(raw_value)
    except json.JSONDecodeError as exc:
        raise RuntimeError("LLM_TENANT_POLICIES_JSON must be valid JSON") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("LLM_TENANT_POLICIES_JSON must be a JSON object")
    policies: dict[str, str] = {}
    for raw_tenant, raw_policy in payload.items():
        tenant = str(raw_tenant).strip()
        policy = str(raw_policy).strip().lower()
        if not tenant:
            raise RuntimeError("LLM tenant policy key must be non-empty")
        if policy not in {"allow_raw", "deny"}:
            raise RuntimeError("LLM tenant policy must be allow_raw or deny")
        policies[tenant] = policy
    return policies


@lru_cache(maxsize=16)
def _parse_api_credentials(value: str) -> tuple[ApiCredential, ...]:
    raw_value = value.strip()
    if not raw_value:
        return ()
    try:
        payload = json.loads(raw_value)
    except json.JSONDecodeError as exc:
        raise RuntimeError("APP_API_CREDENTIALS_JSON must be valid JSON") from exc
    if not isinstance(payload, list):
        raise RuntimeError("APP_API_CREDENTIALS_JSON must be a JSON array")

    credentials: list[ApiCredential] = []
    credential_ids: set[str] = set()
    key_hashes: set[str] = set()
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            raise RuntimeError(f"API credential at index {index} must be an object")
        fields = frozenset(item)
        unknown = fields - _CREDENTIAL_FIELDS
        if unknown:
            if any(name.lower() in {"key", "api_key", "secret", "plaintext_key"} for name in unknown):
                raise RuntimeError("plaintext API key fields are forbidden in APP_API_CREDENTIALS_JSON")
            raise RuntimeError(
                "Unknown API credential fields are forbidden: "
                + ", ".join(sorted(str(name) for name in unknown))
            )
        missing = _CREDENTIAL_REQUIRED_FIELDS - fields
        if missing:
            raise RuntimeError(
                "API credential is missing required fields: "
                + ", ".join(sorted(missing))
            )

        credential_id = _required_string(item, "credential_id", index)
        actor_id = _required_string(item, "actor_id", index)
        tenant_id = _required_string(item, "tenant_id", index)
        roles = _string_set(item, "roles", index)
        scopes = _string_set(item, "scopes", index)
        key_sha256 = _required_string(item, "key_sha256", index).lower()
        if not _SHA256_PATTERN.fullmatch(key_sha256):
            raise RuntimeError("API credential key_sha256 must be a 64-character SHA-256 hex digest")
        expires_at = _parse_expiry(item.get("expires_at"), index)
        revoked = item.get("revoked", False)
        if not isinstance(revoked, bool):
            raise RuntimeError(f"API credential revoked at index {index} must be boolean")
        if credential_id in credential_ids:
            raise RuntimeError(f"Duplicate API credential_id is forbidden: {credential_id}")
        if key_sha256 in key_hashes:
            raise RuntimeError("Duplicate API credential key_sha256 digest is forbidden")
        credential_ids.add(credential_id)
        key_hashes.add(key_sha256)
        credentials.append(
            ApiCredential(
                credential_id=credential_id,
                actor_id=actor_id,
                tenant_id=tenant_id,
                roles=roles,
                scopes=scopes,
                key_sha256=key_sha256,
                expires_at=expires_at,
                revoked=revoked,
            )
        )
    return tuple(credentials)


@lru_cache(maxsize=16)
def _parse_users(value: str) -> tuple[UserAccount, ...]:
    raw_value = value.strip()
    if not raw_value:
        return ()
    try:
        payload = json.loads(raw_value)
    except json.JSONDecodeError as exc:
        raise RuntimeError("APP_USERS_JSON must be valid JSON") from exc
    if not isinstance(payload, list):
        raise RuntimeError("APP_USERS_JSON must be a JSON array")

    users: list[UserAccount] = []
    usernames: set[str] = set()
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            raise RuntimeError(f"user at index {index} must be an object")
        unknown = frozenset(item) - _USER_FIELDS
        if unknown:
            if any(name.lower() in {"password", "plaintext_password", "secret"} for name in unknown):
                raise RuntimeError("plaintext password fields are forbidden in APP_USERS_JSON")
            raise RuntimeError("Unknown user fields are forbidden: " + ", ".join(sorted(unknown)))
        missing = _USER_REQUIRED_FIELDS - frozenset(item)
        if missing:
            raise RuntimeError("User is missing required fields: " + ", ".join(sorted(missing)))
        username = _required_string(item, "username", index)
        if username in usernames:
            raise RuntimeError(f"Duplicate username is forbidden: {username}")
        password_hash = _required_string(item, "password_hash", index)
        if not _PASSWORD_HASH_PATTERN.fullmatch(password_hash):
            raise RuntimeError("User password_hash must be a PBKDF2 SHA-256 digest")
        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            raise RuntimeError(f"User enabled at index {index} must be boolean")
        usernames.add(username)
        users.append(
            UserAccount(
                username=username,
                actor_id=_required_string(item, "actor_id", index),
                tenant_id=_required_string(item, "tenant_id", index),
                roles=_string_set(item, "roles", index),
                scopes=_string_set(item, "scopes", index),
                password_hash=password_hash,
                enabled=enabled,
            )
        )
    return tuple(users)


def _required_string(item: dict[str, Any], field: str, index: int) -> str:
    value = item.get(field)
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"API credential {field} at index {index} must be a non-empty string")
    return value.strip()


def _string_set(item: dict[str, Any], field: str, index: int) -> frozenset[str]:
    value = item.get(field)
    if not isinstance(value, list):
        raise RuntimeError(f"API credential {field} at index {index} must be a string array")
    normalized: list[str] = []
    for entry in value:
        if not isinstance(entry, str) or not entry.strip():
            raise RuntimeError(
                f"API credential {field} at index {index} must contain non-empty strings"
            )
        normalized.append(entry.strip())
    if len(normalized) != len(set(normalized)):
        raise RuntimeError(f"API credential {field} at index {index} contains duplicates")
    return frozenset(normalized)


def _parse_expiry(value: Any, index: int) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(
            f"API credential expires_at at index {index} must be an ISO 8601 timestamp or null"
        )
    normalized = value.strip()
    if normalized.endswith(("Z", "z")):
        normalized = normalized[:-1] + "+00:00"
    try:
        expires_at = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise RuntimeError(
            f"API credential expires_at at index {index} must be an ISO 8601 timestamp"
        ) from exc
    if expires_at.tzinfo is None or expires_at.utcoffset() is None:
        raise RuntimeError(f"API credential expires_at at index {index} must include a timezone")
    return expires_at.astimezone(UTC)


settings = Settings()

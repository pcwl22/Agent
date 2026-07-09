"""System health, security, and audit routes."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from app.api_helpers import store_name
from app.auth import require_api_key
from app.config import settings
from app.contract_taxonomy import contract_type_options
from app.cuad_span_extractor import span_extraction_health
from app.dependencies import get_store
from app.models import AuditLogEntry
from app.schemas import ContractTypeOption, HealthResponse, SecurityPolicyResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
def health(store: Any = Depends(get_store)) -> HealthResponse:
    """健康检查。llm_enabled 反映是否配置了 API key。"""
    span_health = span_extraction_health()
    return HealthResponse(
        llm_enabled=bool(settings.deepseek_api_key),
        span_extraction_available=bool(span_health["available"]),
        span_extraction_default_enabled=settings.span_extraction_default_enabled,
        span_extraction_provider=settings.span_extraction_provider,
        span_extraction_local_model=settings.span_extraction_local_model,
        span_extraction_status=str(span_health["status"]),
        span_extraction_error=str(span_health["error"]),
        auth_enabled=bool(settings.app_api_key),
        persistent_store=store_name(store),
    )


@router.get(
    "/contract-types",
    response_model=list[ContractTypeOption],
    dependencies=[Depends(require_api_key)],
)
def list_contract_types() -> list[ContractTypeOption]:
    """返回后端合同类型 taxonomy,供前端筛选和规则测试复用。"""
    return [ContractTypeOption(**item) for item in contract_type_options(include_all=True)]


@router.get(
    "/security/policy",
    response_model=SecurityPolicyResponse,
    dependencies=[Depends(require_api_key)],
)
def security_policy() -> SecurityPolicyResponse:
    """返回当前企业试点安全策略状态。"""
    return SecurityPolicyResponse(
        auth_enabled=bool(settings.app_api_key),
        tenant_isolation="single_tenant_workspace",
        data_redaction="report_export_and_logs_should_use_redacted_text",
        retention_policy="local_reports_retained_until_operator_deletes",
        audit_logging="enabled_when_store_supports_audit_logs",
    )


@router.get(
    "/audit-logs",
    response_model=list[AuditLogEntry],
    dependencies=[Depends(require_api_key)],
)
def list_audit_logs(
    limit: int = Query(default=50, ge=1, le=500),
    store: Any = Depends(get_store),
) -> list[AuditLogEntry]:
    """查看最近审计日志。"""
    if not hasattr(store, "list_audit_logs"):
        return []
    return store.list_audit_logs(limit=limit)

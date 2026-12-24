import type { HealthResponse, SecurityPolicy } from "@/types";

const POLICY_LABELS: Record<string, string> = {
  single_tenant_workspace: "单工作区",
  local_single_tenant_legacy: "本地单租户模式",
  local_single_tenant_only: "本地单租户模式",
  postgresql_rls_from_actor_context: "PostgreSQL 行级租户隔离",
  report_export_and_logs_should_use_redacted_text: "导出与日志使用脱敏文本",
  local_reports_retained_until_operator_deletes: "报告保留至人工删除",
  enabled_when_store_supports_audit_logs: "存储支持时启用",
  tenant_hash_chain_append_only: "租户级哈希链追加审计",
  best_effort_local_audit: "本地尽力审计",
  allow_raw: "允许发送合同原文",
  deny: "禁止发送合同原文",
};

export function readablePolicy(value: string | undefined, fallback = "待检测"): string {
  if (!value) return fallback;
  return POLICY_LABELS[value] ?? value;
}

export function uploadLimitLabel(maxUploadMb: number | undefined): string {
  if (!Number.isFinite(maxUploadMb) || Number(maxUploadMb) < 0) return "待检测";
  return `${Number(maxUploadMb)} MB`;
}

export interface AuthPresentation {
  statusText: string;
  description: string;
  policyLabel: string;
  policyDetail: string;
}

/**
 * Resolves explicit authentication status without ever falsely claiming auth
 * is disabled when the backend is unreachable or returned 401/500.
 */
export function resolveAuthPresentation(
  health: HealthResponse | null,
  securityPolicy: SecurityPolicy | null,
): AuthPresentation {
  const authKnownEnabled = health?.auth_enabled === true || securityPolicy?.auth_enabled === true;
  const authKnownDisabled = health !== null && health.auth_enabled === false;

  if (authKnownEnabled) {
    return {
      statusText: "已启用",
      description: "后端已启用用户登录，请登录后使用",
      policyLabel: "企业会话认证",
      policyDetail: "基于 HttpOnly Cookie 会话校验",
    };
  }
  if (authKnownDisabled) {
    return {
      statusText: "未启用",
      description: "接口无需登录（仅限本地单人开发模式）",
      policyLabel: "开发直连",
      policyDetail: "服务端显式关闭登录验证",
    };
  }
  return {
    statusText: "认证状态未知",
    description: "尚未确认服务端认证配置，请先检测连接",
    policyLabel: "状态待核验",
    policyDetail: "尚未获取到后端安全策略",
  };
}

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

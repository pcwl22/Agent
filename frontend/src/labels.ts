/*
 * frontend/src/labels.ts
 * Module purpose: TypeScript source for the contract review frontend. Keep exports typed and side effects explicit.
 */

import type { ReviewStatus, RiskLevel } from "./types";

export const riskLabel: Record<RiskLevel, string> = {
  high: "高危",
  medium: "中危",
  low: "低危",
  info: "提示",
};

/**
 * riskLabel lookup for loosely typed risk values (e.g. RuleItem.risk_level is a
 * plain string from the backend); unknown values fall back to the raw value.
 */
export function riskText(value: string): string {
  return (riskLabel as Record<string, string>)[value] ?? value;
}

const sourceLabel: Record<string, string> = {
  rule: "规则命中",
  llm: "AI 判断",
  span: "Span 证据",
  hybrid: "规则+AI",
  manual: "人工补充",
};

export function sourceText(sourceType: string): string {
  return sourceLabel[sourceType] ?? sourceType;
}

export const statusLabel: Record<ReviewStatus, string> = {
  pending: "待审查",
  confirmed: "确认",
  dismissed: "误报",
  resolved: "修改",
};

export const riskOptions: Array<{ label: string; value: RiskLevel | "all" }> = [
  { label: "全部风险", value: "all" },
  { label: riskLabel.high, value: "high" },
  { label: riskLabel.medium, value: "medium" },
  { label: riskLabel.low, value: "low" },
  { label: riskLabel.info, value: "info" },
];

export const statusOptions: Array<{ label: string; value: ReviewStatus | "all" }> = [
  { label: "全部状态", value: "all" },
  { label: statusLabel.pending, value: "pending" },
  { label: statusLabel.confirmed, value: "confirmed" },
  { label: statusLabel.dismissed, value: "dismissed" },
  { label: statusLabel.resolved, value: "resolved" },
];

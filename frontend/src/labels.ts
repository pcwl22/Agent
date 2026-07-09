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

export const statusLabel: Record<ReviewStatus, string> = {
  pending: "待复核",
  confirmed: "确认风险",
  dismissed: "误报忽略",
  resolved: "已处理",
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

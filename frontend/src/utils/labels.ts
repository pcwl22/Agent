import type { ReviewPerspective, ReviewStatus, RiskLevel } from "@/types";

export const riskLabel: Record<RiskLevel, string> = {
  high: "高危",
  medium: "中危",
  low: "低危",
  info: "提示",
};

export const riskTagTheme: Record<RiskLevel, "danger" | "warning" | "primary" | "default"> = {
  high: "danger",
  medium: "warning",
  low: "primary",
  info: "default",
};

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
  confirmed: "已确认",
  dismissed: "已误报",
  resolved: "已修改",
};

export const statusTagTheme: Record<ReviewStatus, "default" | "success" | "warning" | "primary"> = {
  pending: "warning",
  confirmed: "primary",
  dismissed: "default",
  resolved: "success",
};

export const perspectiveLabel: Record<ReviewPerspective, string> = {
  neutral: "中立视角",
  party_a: "甲方视角",
  party_b: "乙方视角",
};

export const perspectiveOptions: Array<{ label: string; value: ReviewPerspective; note: string }> = [
  { label: "中立", value: "neutral", note: "客观识别条款本身风险" },
  { label: "甲方", value: "party_a", note: "把甲方视为我方立场" },
  { label: "乙方", value: "party_b", note: "把乙方视为我方立场" },
];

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

export function normalizeReviewPerspective(value: unknown): ReviewPerspective {
  if (value === "party_a" || value === "party_b" || value === "neutral") {
    return value;
  }
  return "neutral";
}

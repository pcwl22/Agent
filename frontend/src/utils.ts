/*
 * frontend/src/utils.ts
 * Module purpose: TypeScript source for the contract review frontend. Keep exports typed and side effects explicit.
 */

import type { Finding, ReviewReport, ReviewStatus, RiskLevel } from "./types";

export const riskWeight: Record<string, number> = {
  high: 3,
  medium: 2,
  low: 1,
  info: 0,
};

export function authHeaders(apiKey: string): Record<string, string> {
  return apiKey ? { "X-API-Key": apiKey } : {};
}

/**
 * Shared date formatter (zh-CN locale). Unparseable values fall back to the
 * raw input instead of "Invalid Date". `style: "short"` renders MM/DD only.
 */
export function formatDate(value: string, style: "full" | "short" = "full"): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  if (style === "short") return date.toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit" });
  return date.toLocaleString("zh-CN", { hour12: false });
}

export function formatPercent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

export function formatMetric(value: number, percent = false): string {
  return percent ? `${(value * 100).toFixed(2)}%` : String(value);
}

export function filterFindings(
  findings: Finding[],
  riskLevels: Set<RiskLevel> | null,
  statuses: Set<ReviewStatus> | null,
): Finding[] {
  return findings
    .filter((finding) => {
      if (riskLevels && !riskLevels.has(finding.risk_level)) return false;
      if (statuses && !statuses.has(finding.review_status ?? "pending")) return false;
      return true;
    })
    .slice()
    .sort((a, b) => {
      const riskDelta = (riskWeight[b.risk_level] ?? -1) - (riskWeight[a.risk_level] ?? -1);
      if (riskDelta) return riskDelta;
      if (a.clause_id && !b.clause_id) return -1;
      if (!a.clause_id && b.clause_id) return 1;
      return 0;
    });
}

export function isClauseAnchoredFinding(finding: Finding): boolean {
  return finding.evidence.source_type !== "manual" && Boolean(finding.clause_id);
}

export function pdfFilename(report: Pick<ReviewReport, "contract_name">): string {
  const raw = report.contract_name?.trim() || "contract_review";
  const clean = raw.replace(/[\/\\:*?"<>|\x00-\x1f]/g, "_");
  return clean.toLowerCase().endsWith(".pdf") ? clean : `${clean}.pdf`;
}

export function modifiedContractFilename(
  report: Pick<ReviewReport, "contract_name">,
): string {
  const raw = report.contract_name?.trim() || "contract";
  const clean = raw.replace(/[\/\\:*?"<>|\x00-\x1f]/g, "_").replace(/\.[^.]+$/, "");
  return `${clean}-修改稿.docx`;
}

export function clauseRiskMap(report: ReviewReport): Record<string, RiskLevel> {
  const out: Record<string, RiskLevel> = {};
  for (const finding of report.findings) {
    if (!finding.clause_id) continue;
    const current = out[finding.clause_id];
    if (!current || riskWeight[finding.risk_level] > riskWeight[current]) {
      out[finding.clause_id] = finding.risk_level;
    }
  }
  return out;
}

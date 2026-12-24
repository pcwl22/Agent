import type { Finding, ReviewReport, ReviewStatus, RiskLevel } from "@/types";

export const riskWeight: Record<string, number> = {
  high: 3,
  medium: 2,
  low: 1,
  info: 0,
};

export function filterFindings(
  findings: Finding[],
  riskLevels: Set<RiskLevel> | null,
  statuses: Set<ReviewStatus> | null,
  keyword = "",
): Finding[] {
  const needle = keyword.trim().toLocaleLowerCase();
  return findings
    .filter((finding) => {
      if (riskLevels && !riskLevels.has(finding.risk_level)) return false;
      if (statuses && !statuses.has(finding.review_status ?? "pending")) return false;
      if (needle) {
        const haystack = [
          finding.title,
          finding.detail,
          finding.suggestion,
          finding.evidence.quote ?? "",
          finding.evidence.rule_id ?? "",
        ]
          .join("\n")
          .toLocaleLowerCase();
        if (!haystack.includes(needle)) return false;
      }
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

export function rewriteSuggestionOf(finding: Finding): string {
  const value = finding.metadata?.rewrite_suggestion;
  return typeof value === "string" ? value : "";
}

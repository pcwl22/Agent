import type { AppNavKey, AuthMeResponse, GovernanceSection } from "@/types";

export const GOVERNANCE_SECTIONS: readonly GovernanceSection[] = [
  "library",
  "test",
  "candidates",
  "real-samples",
  "feedback",
  "coverage",
  "evaluation",
] as const;

export const GOVERNANCE_SECTION_LABELS: Record<GovernanceSection, string> = {
  library: "规则库管理",
  test: "测试沙盒",
  candidates: "候选队列",
  "real-samples": "真实样本",
  feedback: "人工反馈",
  coverage: "覆盖矩阵",
  evaluation: "评估仪表盘",
};

export function isGovernanceSection(value: unknown): value is GovernanceSection {
  return typeof value === "string" && (GOVERNANCE_SECTIONS as readonly string[]).includes(value);
}

export function canAccessGovernanceSection(
  identity: AuthMeResponse | null,
  section: GovernanceSection,
): boolean {
  const caps = identity?.capabilities;
  if (!caps) return false;
  if (section === "library") return caps.rules_read;
  if (section === "test") return caps.rules_test;
  if (section === "coverage") return caps.evaluation_read && caps.rules_read;
  return caps.evaluation_read;
}

export function accessibleGovernanceSections(identity: AuthMeResponse | null): GovernanceSection[] {
  return GOVERNANCE_SECTIONS.filter((section) => canAccessGovernanceSection(identity, section));
}

export function canAccessNavKey(
  identity: AuthMeResponse | null,
  nav: AppNavKey,
  section?: GovernanceSection,
): boolean {
  if (nav === "settings") return true;
  const caps = identity?.capabilities;
  if (!caps) return false;
  if (nav === "workbench" || nav === "contracts" || nav === "reports") {
    return caps.contract_review;
  }
  if (nav === "governance") {
    return section
      ? canAccessGovernanceSection(identity, section)
      : accessibleGovernanceSections(identity).length > 0;
  }
  if (nav === "iterations") return caps.iteration_read;
  return false;
}

export function visibleNavKeys(identity: AuthMeResponse | null): AppNavKey[] {
  const order: AppNavKey[] = ["workbench", "contracts", "reports", "governance", "iterations", "settings"];
  return order.filter((key) => canAccessNavKey(identity, key));
}

export function canDeleteReport(identity: AuthMeResponse | null): boolean {
  if (!identity) return false;
  if (identity.local_development) return true;
  return identity.scopes.includes("*") || identity.scopes.includes("reports:delete");
}

export function defaultRouteForIdentity(identity: AuthMeResponse | null) {
  if (!identity) return { name: "login" as const };
  if (identity.capabilities.contract_review) return { name: "workbench" as const };
  const govSections = accessibleGovernanceSections(identity);
  if (govSections.length) {
    return { name: "governance" as const, params: { section: govSections[0] } };
  }
  if (identity.capabilities.iteration_read) return { name: "iterations" as const };
  return { name: "settings" as const };
}

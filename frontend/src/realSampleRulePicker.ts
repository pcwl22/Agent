import type { RuleItem } from "./types";

function searchableRuleText(rule: RuleItem): string {
  return [
    rule.name,
    rule.display_id,
    rule.id,
    rule.reference,
    rule.risk_level,
  ].join("\n").toLocaleLowerCase();
}

export function filterRealSampleRules(rules: RuleItem[], query: string): RuleItem[] {
  const normalizedQuery = query.trim().toLocaleLowerCase();
  if (!normalizedQuery) return rules;
  return rules.filter((rule) => searchableRuleText(rule).includes(normalizedQuery));
}

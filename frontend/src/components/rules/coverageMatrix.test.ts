import { describe, expect, it } from "vitest";

import type { RuleImprovementItem, RuleItem } from "../../types";
import {
  coverageFeedbackStats,
  coverageLevel,
  coveragePriority,
  coverageRuleMatches,
  coverageSourceText,
} from "./coverageMatrix";

function rule(overrides: Partial<RuleItem> = {}): RuleItem {
  return {
    id: "R-PATTERN-PAYMENT-CYCLE",
    display_id: "付款周期",
    name: "付款周期风险",
    type: "pattern",
    enabled: true,
    risk_level: "medium",
    reference: "付款约定",
    suggestion: "缩短付款周期",
    any_of: ["付款"],
    keywords: ["账期"],
    contract_types: ["general_commercial"],
    scope: "general",
    ...overrides,
  } as RuleItem;
}

describe("coverage matrix", () => {
  it("matches rule identifiers and Chinese evidence terms", () => {
    expect(coverageRuleMatches(rule(), ["PAYMENT"])).toBe(true);
    expect(coverageRuleMatches(rule(), ["账期"])).toBe(true);
    expect(coverageRuleMatches(rule(), ["INSURANCE"])).toBe(false);
  });

  it("aggregates feedback and derives actionable priority", () => {
    const improvements = [{
      rule_id: "R-PATTERN-PAYMENT-CYCLE",
      title: "付款周期风险",
      confirmed: 1,
      dismissed: 2,
      pending: 3,
    }] as RuleImprovementItem[];

    const stats = coverageFeedbackStats(improvements, ["PAYMENT"]);

    expect(stats).toEqual({ confirmed: 1, dismissed: 2, pending: 3 });
    expect(coverageLevel(1, 0, 0, stats)).toEqual({ label: "需审查", className: "warn" });
    expect(coveragePriority(0, 0, stats)).toEqual({ label: "P1", className: "risk" });
  });

  it("summarizes enabled rule sources", () => {
    expect(coverageSourceText([])).toBe("未覆盖");
    expect(coverageSourceText([
      rule(),
      rule({ id: "R-PRESENCE-PRICE", type: "presence" }),
    ])).toBe("patterns + presence / 2 条");
  });
});

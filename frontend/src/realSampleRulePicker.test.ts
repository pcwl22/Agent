import { describe, expect, it } from "vitest";

import { filterRealSampleRules } from "./realSampleRulePicker";
import type { RuleItem } from "./types";

function rule(overrides: Partial<RuleItem>): RuleItem {
  return {
    id: "R-PATTERN-PAYMENT-CYCLE",
    display_id: "付款周期过长",
    language: "zh",
    name: "付款周期过长",
    type: "pattern",
    finding_type: "unfavorable",
    risk_level: "medium",
    enabled: true,
    reference: "企业付款政策",
    suggestion: "缩短付款周期",
    keywords: [],
    any_of: [],
    none_of: [],
    capture_hint: "",
    value_kind: "",
    unit_label: "",
    compare: "",
    contract_types: [],
    exclude_contract_types: [],
    applicable_contract_types: [],
    ...overrides,
  };
}

const rules = [
  rule({}),
  rule({
    id: "R-PATTERN-IP-OWNERSHIP",
    display_id: "知识产权归属不利",
    name: "知识产权归属不利",
    risk_level: "high",
    reference: "民法典知识产权条款",
  }),
];

describe("filterRealSampleRules", () => {
  it("returns all rules for a blank query", () => {
    expect(filterRealSampleRules(rules, "  ")).toEqual(rules);
  });

  it("matches localized names and references", () => {
    expect(filterRealSampleRules(rules, "知识产权").map((item) => item.id))
      .toEqual(["R-PATTERN-IP-OWNERSHIP"]);
    expect(filterRealSampleRules(rules, "企业付款").map((item) => item.id))
      .toEqual(["R-PATTERN-PAYMENT-CYCLE"]);
  });

  it("matches stable identifiers and risk levels without case sensitivity", () => {
    expect(filterRealSampleRules(rules, "payment-cycle").map((item) => item.id))
      .toEqual(["R-PATTERN-PAYMENT-CYCLE"]);
    expect(filterRealSampleRules(rules, "HIGH").map((item) => item.id))
      .toEqual(["R-PATTERN-IP-OWNERSHIP"]);
  });

  it("returns an empty list when no rule matches", () => {
    expect(filterRealSampleRules(rules, "不存在的规则")).toEqual([]);
  });
});

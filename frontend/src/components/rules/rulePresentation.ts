/*
 * Pure presentation helpers for the rules workspace. Extracted from
 * RulesModelPage.vue so the library, editor and version-history components
 * render rule identifiers and contract types the same way.
 */
import { categoryText, languageText, ruleDisplayId, ruleScopeText } from "../../ruleDisplay";
import { riskText } from "../../labels";
import type { ContractTypeOption, RuleItem } from "../../types";

export function contractTypeLabel(contractTypes: ContractTypeOption[], value: string): string {
  return contractTypes.find((item) => item.value === value)?.label ?? value;
}

export function contractTypeSummary(contractTypes: ContractTypeOption[], rule: RuleItem): string {
  const types = rule.contract_types ?? [];
  if (!types.length) {
    const excludes = rule.exclude_contract_types ?? [];
    if (excludes.length) {
      return `全部合同，排除 ${excludes.map((value) => contractTypeLabel(contractTypes, value)).join("、")}`;
    }
    return "全部合同";
  }
  return types.map((value) => contractTypeLabel(contractTypes, value)).join("、");
}

export function ruleListMeta(rule: RuleItem): string {
  return `${ruleDisplayId(rule)} / ${languageText(rule.language)} / ${ruleScopeText(rule)}`;
}

export function ruleEditorMeta(contractTypes: ContractTypeOption[], rule: RuleItem): string {
  return `${ruleDisplayId(rule)} / ${categoryText(rule.type)} / ${contractTypeSummary(contractTypes, rule)}`;
}

export function expectedRuleMeta(rule: RuleItem): string {
  return `${riskText(rule.risk_level)} / ${ruleDisplayId(rule)}`;
}

export function ruleFieldText(field: string): string {
  const labels: Record<string, string> = {
    any_of: "命中模式",
    none_of: "排除模式",
    keywords: "关键词",
    suggestion: "修改建议",
    risk_level: "风险等级",
    contract_types: "适用合同类型",
    exclude_contract_types: "排除合同类型",
    enabled: "启用状态",
    name: "规则名称",
    reference: "依据",
  };
  return labels[field] ?? field;
}

import type { ContractTypeOption, RuleItem } from "@/types";

export function categoryText(value: string): string {
  return { presence: "必备条款", pattern: "风险模式" }[value] ?? value;
}

export function ruleLanguage(rule: RuleItem): "zh" | "en" {
  return rule.language ?? (/[\u4e00-\u9fff]/.test(rule.name) ? "zh" : "en");
}

export function languageText(value: "zh" | "en"): string {
  return { zh: "中文", en: "English" }[value];
}

export function ruleDisplayName(rule: RuleItem): string {
  return rule.name || rule.id;
}

export function normalizeChineseRuleId(value: string): string {
  return value.replace(/[^\u4e00-\u9fffA-Za-z0-9]+/g, "").trim() || value;
}

export function normalizeEnglishRuleId(value: string): string {
  return value.replace(/^R-/, "");
}

export function ruleDisplayId(rule: RuleItem): string {
  if (rule.display_id) return rule.display_id;
  if (ruleLanguage(rule) === "zh") return normalizeChineseRuleId(rule.name || rule.id);
  return normalizeEnglishRuleId(rule.id || rule.name);
}

export function ruleScope(rule: RuleItem): "general" | "dedicated" {
  return rule.contract_types?.length ? "dedicated" : "general";
}

export function ruleScopeText(rule: RuleItem): string {
  return ruleScope(rule) === "general" ? "通用" : "专属";
}

export function ruleBelongsToContractType(rule: RuleItem, contractType: string): boolean {
  if (contractType === "all") return true;
  const scopes = rule.contract_types ?? [];
  const excludes = rule.exclude_contract_types ?? [];
  if (excludes.includes(contractType)) return false;
  if (contractType === "general_commercial") return scopes.length === 0;
  return scopes.includes(contractType);
}

export function contractTypeLabel(contractTypes: ContractTypeOption[], code: string): string {
  return contractTypes.find((item) => item.value === code)?.label ?? code;
}

export function contractTypeSummary(contractTypes: ContractTypeOption[], rule: RuleItem): string {
  const scopes = rule.contract_types ?? [];
  if (!scopes.length) return "全部适用合同";
  return scopes.map((code) => contractTypeLabel(contractTypes, code)).join("、");
}

export function ruleFieldText(field: string): string {
  return (
    {
      enabled: "启停状态",
      risk_level: "风险等级",
      suggestion: "修改建议",
      keywords: "关键词",
      any_of: "匹配模式",
      none_of: "排除模式",
      contract_types: "适用合同类型",
      exclude_contract_types: "排除合同类型",
      threshold: "阈值",
      compare: "比较符",
    }[field] ?? field
  );
}

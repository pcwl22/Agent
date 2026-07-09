import type { RuleItem } from "./types";

export function riskText(value: string): string {
  return { high: "高危", medium: "中危", low: "低危", info: "提示" }[value] ?? value;
}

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

export function ruleDisplayId(rule: RuleItem): string {
  if (rule.display_id) {
    return rule.display_id;
  }
  if (ruleLanguage(rule) === "zh") {
    return normalizeChineseRuleId(rule.name || rule.id);
  }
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

export function normalizeChineseRuleId(value: string): string {
  return value.replace(/[^\u4e00-\u9fffA-Za-z0-9]+/g, "").trim() || value;
}

export function normalizeEnglishRuleId(value: string): string {
  return value.replace(/^R-/, "");
}

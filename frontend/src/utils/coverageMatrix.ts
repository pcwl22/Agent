import type { EvaluationSummary, RuleImprovementItem, RuleItem } from "@/types";

export const coverageTopics = [
  {
    topic: "付款与最低承诺",
    match: ["PAYMENT", "PRICE", "PENALTY", "MINIMUM", "COMMITMENT", "价款", "付款", "违约金"],
    next: "用真实样本补充账期、最低消费、阶梯价和总额比例表达。",
  },
  {
    topic: "终止、转让、控制权变更",
    match: ["TERMINATION", "ASSIGNMENT", "CHANGE-OF-CONTROL", "AUTO-RENEW", "解除", "终止", "转让", "控制权"],
    next: "继续校准解除限制、自动续期、转让同意和控制权变更触发表达。",
  },
  {
    topic: "知识产权许可",
    match: ["IP", "LICENSE", "SOURCE", "CODE", "知识产权", "许可", "源代码", "源文件"],
    next: "补行业化成果归属、反向许可、源文件交付和开源组件表达。",
  },
  {
    topic: "责任上限与赔偿",
    match: ["LIABILITY", "DAMAGES", "INDEMN", "责任", "赔偿", "连带", "损失"],
    next: "拆分间接损失、可得利益、惩罚性赔偿和保密/IP 例外责任。",
  },
  {
    topic: "保险、审计、第三方受益",
    match: ["INSURANCE", "AUDIT", "THIRD-PARTY", "BENEFICIARY", "保险", "审计", "第三方"],
    next: "结合人工反馈验证保险、审计权和第三方受益规则是否误报或漏报。",
  },
] as const;

export function coverageRuleMatches(rule: RuleItem, tokens: readonly string[]): boolean {
  const haystack = [
    rule.id,
    rule.display_id,
    rule.name,
    rule.reference,
    rule.suggestion,
    ...rule.any_of,
    ...rule.keywords,
  ]
    .join(" ")
    .toUpperCase();
  return tokens.some((token) => haystack.includes(token.toUpperCase()));
}

export function countCaseMatches(ids: string[], tokens: readonly string[]): number {
  return ids.filter((id) => tokens.some((token) => id.toUpperCase().includes(token.toUpperCase()))).length;
}

export function coverageFeedbackStats(
  improvements: RuleImprovementItem[],
  tokens: readonly string[],
): { confirmed: number; dismissed: number; pending: number } {
  return improvements
    .filter((item) =>
      tokens.some(
        (token) =>
          item.rule_id.toUpperCase().includes(token.toUpperCase()) ||
          item.title.toUpperCase().includes(token.toUpperCase()),
      ),
    )
    .reduce(
      (acc, item) => ({
        confirmed: acc.confirmed + item.confirmed,
        dismissed: acc.dismissed + item.dismissed,
        pending: acc.pending + item.pending,
      }),
      { confirmed: 0, dismissed: 0, pending: 0 },
    );
}

export function coverageSourceText(rulesForTopic: RuleItem[]): string {
  if (!rulesForTopic.length) return "未覆盖";
  const sourceTypes = new Set<string>();
  for (const rule of rulesForTopic) {
    if (rule.type === "presence") sourceTypes.add("presence");
    if (rule.type === "pattern") sourceTypes.add("patterns");
  }
  return `${Array.from(sourceTypes).join(" + ")} / ${rulesForTopic.length} 条`;
}

export function coverageLevel(
  ruleCount: number,
  missed: number,
  violations: number,
  feedbackStats: { confirmed: number; dismissed: number; pending: number },
): { label: string; theme: "success" | "warning" | "danger" } {
  if (!ruleCount) return { label: "空白", theme: "danger" };
  if (missed || violations || feedbackStats.dismissed > feedbackStats.confirmed) {
    return { label: "需审查", theme: "warning" };
  }
  if (ruleCount >= 3 && feedbackStats.pending === 0) return { label: "较高", theme: "success" };
  return { label: "中等", theme: "warning" };
}

export function coveragePriority(
  missed: number,
  violations: number,
  feedbackStats: { confirmed: number; dismissed: number; pending: number },
): { label: string; theme: "danger" | "warning" | "default" } {
  if (missed > 0) return { label: "P0", theme: "danger" };
  if (violations > 0 || feedbackStats.dismissed > 0) return { label: "P1", theme: "danger" };
  return { label: "P2", theme: "warning" };
}

export function coverageNextText(
  base: string,
  ruleCount: number,
  missed: number,
  violations: number,
  feedbackStats: { confirmed: number; dismissed: number; pending: number },
): string {
  const metrics =
    `当前 ${ruleCount} 条规则，真实样本漏报 ${missed}，违规命中 ${violations}，` +
    `人工确认 ${feedbackStats.confirmed}，误报 ${feedbackStats.dismissed}，待审查 ${feedbackStats.pending}。`;
  return `${metrics}${base}`;
}

export function coverageCaseIds(summary: EvaluationSummary | null, field: "missed" | "violations"): string[] {
  return summary?.results.flatMap((item) => item[field]) ?? [];
}

<template>
  <section class="subsection-panel">
    <div class="panel-head compact">
      <div>
        <h4>人工反馈沉淀</h4>
        <p>把确认和误报结果转成规则后续优化依据；修改仅用于修订合同原文和导出。</p>
      </div>
      <button class="outline-icon-button" type="button" @click="$emit('refresh')">刷新</button>
    </div>
    <section v-if="notice" class="notice" role="status">{{ notice }}</section>
    <section v-if="error" class="notice error" role="alert">{{ error }}</section>

    <div class="feedback-guide" aria-label="人工反馈转换说明">
      <article>
        <strong>转真实样本</strong>
        <p>把已确认或误报的人工审查片段写入“真实样本验证”，用于后续自动检测召回和误报。</p>
      </article>
      <article>
        <strong>转规则候选</strong>
        <p>把同一规则的人工反馈整理成“规则候选队列”，供迭代控制台隔离评估、审批晋级或人工驳回。</p>
      </article>
    </div>

    <div v-if="summary" class="evaluation-grid">
      <article class="mini-metric"><span>发现项</span><strong>{{ summary.findings }}</strong><small>{{ summary.reports }} 份报告</small></article>
      <article class="mini-metric"><span>待审查</span><strong>{{ summary.pending }}</strong><small>需继续沉淀的人工判断</small></article>
      <article class="mini-metric"><span>审查结果</span><strong>{{ summary.resolved }} / {{ summary.confirmed }} / {{ summary.dismissed }}</strong><small>修改 / 确认 / 误报</small></article>
      <article class="mini-metric"><span>规则反馈</span><strong>{{ summary.rule_total }}</strong><small>确认 {{ summary.rule_confirmed }} / 误报 {{ summary.rule_dismissed }}</small></article>
    </div>
    <div v-if="improvements.length" class="feedback-queue">
      <article v-for="item in improvements.slice(0, 8)" :key="item.rule_id" class="feedback-card">
        <div class="feedback-card-head">
          <div><strong>{{ item.title }}</strong><small>{{ ruleLabel(item.rule_id) }} / 样本 {{ item.total }} / 待审查 {{ item.pending }}</small></div>
          <span :class="['feedback-priority', item.priority]">{{ priorityText(item.priority) }}</span>
        </div>
        <div class="feedback-action-row"><span>{{ actionText(item.action) }}</span><small>确认 {{ item.confirmed }} / 误报 {{ item.dismissed }}</small></div>
        <div class="feedback-bars" aria-label="人工反馈比例">
          <span class="confirmed" :style="{ width: `${Math.max(item.confirmed_rate * 100, item.confirmed ? 8 : 0)}%` }"></span>
          <span class="dismissed" :style="{ width: `${Math.max(item.dismissed_rate * 100, item.dismissed ? 8 : 0)}%` }"></span>
        </div>
        <p>{{ item.recommendation }}</p>
        <div class="feedback-card-actions">
          <button class="text-button" type="button" :disabled="!canWrite || busyId === item.rule_id || !canConvert(item)" :title="sampleTitle(item)" @click="$emit('convert-sample', item)">转真实样本</button>
          <button class="text-button" type="button" :disabled="!canWrite || busyId === item.rule_id" @click="$emit('convert-candidate', item)">转规则候选</button>
        </div>
      </article>
    </div>
    <section v-else class="empty-results">暂无可沉淀的规则反馈，请先在报告中确认或标记误报。</section>
  </section>
</template>

<script setup lang="ts">
import type { FeedbackSummary, RuleImprovementItem } from "../../types";

defineProps<{
  summary: FeedbackSummary | null;
  improvements: RuleImprovementItem[];
  notice: string;
  error: string;
  busyId: string | null;
  canWrite: boolean;
  ruleLabel: (ruleId: string) => string;
}>();

defineEmits<{
  refresh: [];
  "convert-sample": [item: RuleImprovementItem];
  "convert-candidate": [item: RuleImprovementItem];
}>();

function priorityText(priority: RuleImprovementItem["priority"]): string {
  return { high: "高优先级", medium: "中优先级", low: "低优先级" }[priority];
}

function actionText(action: RuleImprovementItem["action"]): string {
  return { narrow: "收窄误报", promote: "沉淀样本", review: "集中审查", observe: "继续观察" }[action];
}

function canConvert(item: RuleImprovementItem): boolean {
  return item.action === "narrow" ? item.dismissed > 0 : item.confirmed > 0;
}

function sampleTitle(item: RuleImprovementItem): string {
  if (canConvert(item)) return "将人工确认片段沉淀为真实样本";
  return item.action === "narrow" ? "该规则暂无误报片段" : "该规则暂无已确认片段";
}
</script>

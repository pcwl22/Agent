<!--
  frontend/src/components/SummaryBand.vue
  Component purpose: UI module for the contract review platform. Keep props and emits explicit.
-->
<template>
  <section
    v-if="report.pipeline_status !== 'complete'"
    :class="['notice', report.pipeline_status === 'failed' ? 'error' : 'warning']"
    role="alert"
  >
    {{ completenessMessage }}
  </section>
  <section class="summary-band" aria-label="审查概览">
    <article class="summary-main">
      <div>
        <span>总发现</span>
        <small>高危占比 {{ highRiskRate }}</small>
      </div>
      <strong>{{ report.summary.total }}</strong>
    </article>

    <article v-for="metric in metrics" :key="metric.key" :class="['metric', `risk-${metric.key}`]">
      <span>{{ metric.label }}</span>
      <strong>{{ metric.value }}</strong>
      <small>{{ metric.description }}</small>
    </article>
  </section>
  <p class="risk-score-note"><strong>风险关注分：{{ report.risk_score == null ? '暂不评分' : `${report.risk_score}/100` }}</strong> · 分数越高越需关注。待复核/确认的高危计 25、中危计 10、低危计 3，封顶 100；误报和已处理项不计分。</p>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { riskLabel } from "../labels";
import type { ReviewReport, RiskLevel } from "../types";

const props = defineProps<{
  report: ReviewReport;
}>();

const highRiskRate = computed(() => {
  if (!props.report.summary.total) return "0%";
  return `${Math.round((props.report.summary.high / props.report.summary.total) * 100)}%`;
});

const completenessMessage = computed(() => {
  if (props.report.pipeline_status === "failed") return "本次审查未完成，不能作为完整法律审查结果使用。";
  if (props.report.pipeline_status === "degraded") {
    const steps = props.report.degraded_steps.join("、") || "部分步骤";
    return `本次审查发生降级（${steps}），请人工复核后再使用。`;
  }
  return "该历史报告缺少执行完整性信息，建议重新审查。";
});

const metrics = computed<Array<{ key: RiskLevel; label: string; value: number; description: string }>>(() => [
  { key: "high", label: riskLabel.high, value: props.report.summary.high, description: "优先处理" },
  { key: "medium", label: riskLabel.medium, value: props.report.summary.medium, description: "建议复核" },
  { key: "low", label: riskLabel.low, value: props.report.summary.low, description: "留痕关注" },
  { key: "info", label: riskLabel.info, value: props.report.summary.info, description: "信息提示" },
]);
</script>

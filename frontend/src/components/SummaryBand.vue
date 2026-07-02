<!--
  frontend/src/components/SummaryBand.vue
  Component purpose: UI module for the contract review platform. Keep props and emits explicit.
-->
<template>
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

const metrics = computed<Array<{ key: RiskLevel; label: string; value: number; description: string }>>(() => [
  { key: "high", label: riskLabel.high, value: props.report.summary.high, description: "优先处理" },
  { key: "medium", label: riskLabel.medium, value: props.report.summary.medium, description: "建议复核" },
  { key: "low", label: riskLabel.low, value: props.report.summary.low, description: "留痕关注" },
  { key: "info", label: riskLabel.info, value: props.report.summary.info, description: "信息提示" },
]);
</script>

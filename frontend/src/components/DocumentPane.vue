<!--
  frontend/src/components/DocumentPane.vue
  Component purpose: UI module for the contract review platform. Keep props and emits explicit.
-->
<template>
  <article class="document-pane">
    <div class="pane-head">
      <div>
        <h3>合同原文</h3>
        <p>按关联最高风险着色，便于快速定位上下文。</p>
      </div>
      <span>{{ report.clauses.length }} 条</span>
    </div>

    <div class="document">
      <section
        v-for="clause in report.clauses"
        :key="clause.id"
        :class="['clause', clauseRisk[clause.id] ? `mark-${clauseRisk[clause.id]}` : '']"
      >
        <strong v-if="clause.heading">{{ clause.heading }}</strong>
        <p>{{ clause.text }}</p>
      </section>
    </div>
  </article>
</template>

<script setup lang="ts">
import type { ReviewReport, RiskLevel } from "../types";

defineProps<{
  report: ReviewReport;
  clauseRisk: Record<string, RiskLevel>;
}>();
</script>

<!--
  frontend/src/components/FindingsPane.vue
  Component purpose: UI module for the contract review platform. Keep props and emits explicit.
-->
<template>
  <article class="findings-pane">
    <div class="pane-head">
      <div>
        <h3>审查发现</h3>
        <p>{{ findings.length }} / {{ totalFindings }} 项正在显示</p>
      </div>
      <span>人工复核</span>
    </div>

    <div class="filters">
      <label>
        风险等级
        <select :value="riskFilter" @change="onRiskFilterChange">
          <option v-for="option in riskOptions" :key="option.value" :value="option.value">
            {{ option.label }}
          </option>
        </select>
      </label>
      <label>
        复核状态
        <select :value="statusFilter" @change="onStatusFilterChange">
          <option v-for="option in statusOptions" :key="option.value" :value="option.value">
            {{ option.label }}
          </option>
        </select>
      </label>
    </div>

    <div class="finding-list">
      <section v-for="finding in findings" :key="finding.id" class="finding-card">
        <div class="finding-title">
          <span :class="['risk-dot', finding.risk_level]"></span>
          <div>
            <strong>{{ finding.title }}</strong>
            <small>{{ riskLabel[finding.risk_level] }} · {{ statusLabel[finding.review_status] }}</small>
          </div>
        </div>

        <p>{{ finding.detail }}</p>
        <p class="suggestion">{{ finding.suggestion }}</p>
        <blockquote v-if="finding.evidence.quote">{{ finding.evidence.quote }}</blockquote>
        <small v-if="finding.evidence.reference" class="reference">依据：{{ finding.evidence.reference }}</small>

        <div class="review-actions">
          <button @click="$emit('setStatus', finding.id, 'confirmed')">确认</button>
          <button @click="$emit('setStatus', finding.id, 'dismissed')">忽略</button>
          <button @click="$emit('setStatus', finding.id, 'resolved')">已处理</button>
        </div>
      </section>

      <section v-if="!findings.length" class="empty-results">当前筛选条件下暂无发现。</section>
    </div>
  </article>
</template>

<script setup lang="ts">
import { riskLabel, riskOptions, statusLabel, statusOptions } from "../labels";
import type { Finding, ReviewStatus, RiskLevel } from "../types";

defineProps<{
  findings: Finding[];
  totalFindings: number;
  riskFilter: RiskLevel | "all";
  statusFilter: ReviewStatus | "all";
}>();

const emit = defineEmits<{
  "update:riskFilter": [value: RiskLevel | "all"];
  "update:statusFilter": [value: ReviewStatus | "all"];
  setStatus: [findingId: string, status: ReviewStatus];
}>();

function onRiskFilterChange(event: Event) {
  emit("update:riskFilter", (event.target as HTMLSelectElement).value as RiskLevel | "all");
}

function onStatusFilterChange(event: Event) {
  emit("update:statusFilter", (event.target as HTMLSelectElement).value as ReviewStatus | "all");
}
</script>

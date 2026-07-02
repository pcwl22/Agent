<!--
  Reports archive page.
  Renders persisted review reports in the right-side workspace and opens selected reports.
-->
<template>
  <section class="content-panel">
    <div class="panel-head">
      <div>
        <h3>历史报告</h3>
        <p>{{ reports.length }} 份已持久化，可打开复核或导出 PDF。</p>
      </div>
      <button class="icon-button" title="刷新" @click="$emit('refreshReports')">↻</button>
    </div>

    <div class="archive-grid">
      <button
        v-for="item in reports"
        :key="item.report_id"
        :class="['archive-card', { active: activeReportId === item.report_id }]"
        @click="$emit('loadReport', item.report_id)"
      >
        <strong>{{ item.contract_name }}</strong>
        <span>{{ item.contract_type }}</span>
        <small>{{ item.total_findings }} 项 · 高危 {{ item.high }} · {{ formatDate(item.created_at) }}</small>
      </button>
    </div>

    <p v-if="!reports.length" class="muted">暂无历史报告</p>
  </section>
</template>

<script setup lang="ts">
import type { ReportListItem } from "../types";

defineProps<{
  reports: ReportListItem[];
  activeReportId?: string | null;
}>();

defineEmits<{
  refreshReports: [];
  loadReport: [reportId: string];
}>();

function formatDate(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit" });
}
</script>

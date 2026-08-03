<!--
  Reports archive page.
  Renders persisted review reports in the right-side workspace and opens selected reports.
-->
<template>
  <section class="content-panel">
    <div class="panel-head">
      <div>
        <h3>历史报告</h3>
        <p>{{ reports.length }} 份已持久化，可打开复核、导出 PDF 或删除归档。</p>
      </div>
      <button class="icon-button" title="刷新报告" aria-label="刷新报告" @click="$emit('refreshReports')">
        <RefreshCw :size="17" :stroke-width="1.8" aria-hidden="true" />
      </button>
    </div>

    <div class="archive-grid">
      <article
        v-for="item in reports"
        :key="item.report_id"
        :class="['archive-card', { active: activeReportId === item.report_id }]"
      >
        <button class="archive-open" @click="$emit('loadReport', item.report_id)">
          <strong>{{ item.contract_name }}</strong>
          <span>{{ item.contract_type }}</span>
          <small>{{ item.total_findings }} 项 / 高危 {{ item.high }} / {{ formatDate(item.created_at, "short") }}</small>
        </button>
        <button class="icon-button danger-icon" title="删除历史报告" aria-label="删除历史报告" @click="confirmDelete(item)">
          <Trash2 :size="16" :stroke-width="1.8" aria-hidden="true" />
        </button>
      </article>
    </div>

    <p v-if="!reports.length" class="muted">暂无历史报告</p>
    <button v-if="hasMore" class="text-button" @click="$emit('loadMore')">加载更多</button>
  </section>
</template>

<script setup lang="ts">
import { RefreshCw, Trash2 } from "@lucide/vue";
import { formatDate } from "../utils";
import type { ReportListItem } from "../types";

defineProps<{
  reports: ReportListItem[];
  activeReportId?: string | null;
  hasMore?: boolean;
}>();

const emit = defineEmits<{
  refreshReports: [];
  loadMore: [];
  loadReport: [reportId: string];
  deleteReport: [reportId: string];
}>();

function confirmDelete(item: ReportListItem) {
  const ok = window.confirm(`确认删除历史报告“${item.contract_name}”？删除后不能从归档列表恢复。`);
  if (ok) emit("deleteReport", item.report_id);
}
</script>

<template>
  <t-card :bordered="true" size="small" class="workbench-toolbar-card">
    <div class="toolbar-top">
      <div class="toolbar-title-area">
        <div class="toolbar-heading-row">
          <t-tag theme="success" variant="light" size="small">rev.{{ report.revision }}</t-tag>
          <h2 class="contract-heading">{{ report.contract_name }}</h2>
          <t-tag variant="outline" size="small">{{ report.contract_type }}</t-tag>
          <t-tag theme="primary" variant="light" size="small">{{ perspectiveLabel[report.review_perspective] }}</t-tag>
        </div>
        <div class="toolbar-meta-row">
          <span class="mono-code">{{ report.report_id }}</span>
          <span>·</span>
          <span>生成于 {{ formatDate(report.created_at) }}</span>
          <span>·</span>
          <span>共 {{ report.clauses.length }} 条条款</span>
          <span>·</span>
          <span class="risk-score-chip" :class="riskScoreClass">
            风险关注分：{{ report.risk_score == null ? "暂不评分" : `${report.risk_score}/100` }}
          </span>
        </div>
      </div>

      <div class="toolbar-actions">
        <t-button variant="outline" size="small" @click="$emit('openTrace')">
          <template #icon><TimeIcon /></template>
          Trace / 修订记录 ({{ report.modification_history.length }})
        </t-button>

        <t-dropdown
          :options="exportOptions"
          :min-column-width="190"
          :max-column-width="320"
          @click="onExportSelect"
        >
          <t-button variant="outline" size="small">
            <template #icon><DownloadIcon /></template>
            导出报告
          </t-button>
        </t-dropdown>

        <t-button theme="primary" size="small" @click="$emit('downloadModified')">
          <template #icon><EditIcon /></template>
          导出修改稿
        </t-button>

        <t-button variant="text" size="small" @click="$emit('newReview')">
          <template #icon><UploadIcon /></template>
          上传新合同
        </t-button>
      </div>
    </div>

    <t-alert
      v-if="report.pipeline_status !== 'complete'"
      :theme="report.pipeline_status === 'failed' ? 'error' : 'warning'"
      :message="completenessMessage"
      class="completeness-alert"
    />
  </t-card>
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { DropdownOption } from "tdesign-vue-next";
import { DownloadIcon, EditIcon, TimeIcon, UploadIcon } from "tdesign-icons-vue-next";
import type { ReviewReport } from "@/types";
import { formatDate } from "@/utils/format";
import { perspectiveLabel } from "@/utils/labels";

const props = defineProps<{
  report: ReviewReport;
}>();

const emit = defineEmits<{
  newReview: [];
  downloadPdf: [];
  downloadModified: [];
  downloadReport: [format: "markdown" | "docx"];
  openTrace: [];
}>();

const exportOptions = [
  { content: "下载 PDF 审查报告", value: "pdf" },
  { content: "导出 Markdown 报告 (.md)", value: "markdown" },
  { content: "导出 Word 报告 (.docx)", value: "docx" },
];

const riskScoreClass = computed(() => {
  const score = props.report.risk_score ?? 0;
  if (score >= 60) return "score-high";
  if (score >= 25) return "score-medium";
  return "score-low";
});

const completenessMessage = computed(() => {
  if (props.report.pipeline_status === "failed") {
    return "本次审查未完成，不能作为完整法律审查结果使用。";
  }
  if (props.report.pipeline_status === "degraded") {
    const steps = props.report.degraded_steps.join("、") || "部分步骤";
    return `本次审查发生降级（${steps}），请人工复核后再使用。`;
  }
  return "该历史报告缺少执行完整性信息，建议重新审查。";
});

function onExportSelect(option: DropdownOption): void {
  if (option.value === "pdf") emit("downloadPdf");
  if (option.value === "markdown") emit("downloadReport", "markdown");
  if (option.value === "docx") emit("downloadReport", "docx");
}
</script>

<style scoped>
.workbench-toolbar-card {
  border-radius: var(--td-radius-medium);
}

.toolbar-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.toolbar-title-area {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.toolbar-heading-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.contract-heading {
  margin: 0;
  font-size: 17px;
  font-weight: 700;
  color: var(--td-text-color-primary);
}

.toolbar-meta-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.risk-score-chip {
  font-weight: 700;
  padding: 1px 8px;
  border-radius: 4px;
}

.score-high {
  background: var(--risk-high-bg);
  color: var(--risk-high-color);
}

.score-medium {
  background: var(--risk-medium-bg);
  color: var(--risk-medium-color);
}

.score-low {
  background: var(--risk-low-bg);
  color: var(--risk-low-color);
}

.toolbar-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.completeness-alert {
  margin-top: 10px;
}
</style>

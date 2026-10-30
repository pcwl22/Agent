<!--
  frontend/src/components/WorkspaceHeader.vue
  Component purpose: UI module for the contract review platform. Keep props and emits explicit.
-->
<template>
  <header class="detail-header">
    <div class="breadcrumb">合同审查 / 报告详情 / 高级审查</div>

    <div class="detail-header-main">
      <div class="detail-title">
        <span class="status-tag" :class="{ active: report }">{{ report ? "已生成" : "待开始" }}</span>
        <h2>{{ report?.contract_name ?? "审查工作台" }}</h2>
        <p>
          {{
            report
              ? `${report.report_id} · ${report.contract_type}`
              : "上传合同或从历史记录打开报告，查看风险、证据链和人工审查状态。"
          }}
        </p>
      </div>

      <div class="top-actions">
        <button class="ghost-button button-with-icon" @click="$emit('newReview')">
          <FilePlus2 :size="16" aria-hidden="true" />
          <span>上传新合同</span>
        </button>
        <button class="ghost-button button-with-icon" :disabled="!report" @click="$emit('downloadPdf')">
          <FileDown :size="16" aria-hidden="true" />
          <span>下载 PDF</span>
        </button>
        <button class="primary-button button-with-icon" :disabled="!report" @click="$emit('downloadModifiedContract')">
          <FilePenLine :size="16" aria-hidden="true" />
          导出修改稿
        </button>
        <button class="ghost-button" :disabled="!report" @click="$emit('downloadReport', 'markdown')">导出 Markdown</button>
        <button class="ghost-button" :disabled="!report" @click="$emit('downloadReport', 'docx')">导出报告 DOCX</button>
      </div>
    </div>

    <dl v-if="report" class="detail-meta">
      <div>
        <dt>报告编号</dt>
        <dd>{{ report.report_id }}</dd>
      </div>
      <div>
        <dt>合同类型</dt>
        <dd>{{ report.contract_type }}</dd>
      </div>
      <div>
        <dt>审查视角</dt>
        <dd>{{ perspectiveText(report.review_perspective) }}</dd>
      </div>
      <div>
        <dt>生成时间</dt>
        <dd>{{ formatDate(report.created_at) }}</dd>
      </div>
      <div>
        <dt>条款数量</dt>
        <dd>{{ report.clauses.length }} 条</dd>
      </div>
    </dl>
  </header>
</template>

<script setup lang="ts">
import { FileDown, FilePenLine, FilePlus2 } from "@lucide/vue";
import { formatDate } from "../utils";
import type { ReviewReport } from "../types";

defineProps<{
  report: ReviewReport | null;
}>();

defineEmits<{
  downloadReport: [format: "markdown" | "docx"];
  newReview: [];
  downloadPdf: [];
  downloadModifiedContract: [];
}>();

function perspectiveText(value: ReviewReport["review_perspective"]): string {
  const labels = {
    neutral: "中立",
    party_a: "甲方",
    party_b: "乙方",
  };
  return labels[value] ?? "中立";
}
</script>

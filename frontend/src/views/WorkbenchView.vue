<template>
  <section class="page-container workbench-view">
    <t-alert
      v-if="review.error"
      theme="error"
      :message="review.error"
      close
      @close="review.error = ''"
    />

    <template v-if="review.report">
      <WorkbenchToolbar
        :report="review.report"
        @new-review="handleNewReview"
        @download-pdf="handleDownloadPdf"
        @download-modified="handleDownloadModified"
        @download-report="handleDownloadReport"
        @open-trace="traceDrawerOpen = true"
      />

      <div class="workbench-split-panes">
        <DocumentReader
          :report="review.report"
          :clause-risk="review.clauseRisk"
          :active-finding-id="review.activeFindingId"
          :focus-token="review.focusToken"
          :risk-filter="review.riskFilter"
          :status-filter="review.statusFilter"
          @select-finding="review.selectFinding($event)"
        />

        <FindingsWorkspace
          v-model:risk-filter="review.riskFilter"
          v-model:status-filter="review.statusFilter"
          v-model:keyword-filter="review.keywordFilter"
          :report="review.report"
          :findings="review.filteredFindings"
          :total-count="review.paneFindings.length"
          :active-finding-id="review.activeFindingId"
          @select-finding="review.selectFinding($event)"
          @set-status="handleSetStatus"
          @open-edit-drawer="openEditDrawer"
          @add-manual-finding="handleAddManualFinding"
        />
      </div>

      <ClauseDiffDrawer
        :visible="diffDrawerOpen"
        :report="review.report"
        :finding="editingFinding"
        @close="diffDrawerOpen = false"
        @save="handleSaveClauseEdit"
      />

      <TraceHistoryDrawer
        :visible="traceDrawerOpen"
        :report="review.report"
        @close="traceDrawerOpen = false"
      />
    </template>

    <UploadWorkspace v-else />
  </section>
</template>

<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { MessagePlugin } from "tdesign-vue-next";
import ClauseDiffDrawer from "@/components/workbench/ClauseDiffDrawer.vue";
import DocumentReader from "@/components/workbench/DocumentReader.vue";
import FindingsWorkspace from "@/components/workbench/FindingsWorkspace.vue";
import TraceHistoryDrawer from "@/components/workbench/TraceHistoryDrawer.vue";
import UploadWorkspace from "@/components/workbench/UploadWorkspace.vue";
import WorkbenchToolbar from "@/components/workbench/WorkbenchToolbar.vue";
import { useAuthStore } from "@/stores/auth";
import { useReviewStore } from "@/stores/review";
import type { Finding, ManualFindingPayload, ReviewStatus } from "@/types";
import { modifiedContractFilename, pdfFilename } from "@/utils/filenames";
import { downloadBlob } from "@/utils/format";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const review = useReviewStore();

const diffDrawerOpen = ref(false);
const traceDrawerOpen = ref(false);
const editingFinding = ref<Finding | null>(null);

watch(
  () => route.params.reportId,
  (rawId) => {
    const reportId = typeof rawId === "string" ? rawId.trim() : "";
    if (reportId && review.report?.report_id !== reportId) {
      void review.loadReport(reportId);
    }
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  review.stopJobPolling();
});

function openEditDrawer(finding: Finding): void {
  review.selectFinding(finding.id);
  editingFinding.value = finding;
  diffDrawerOpen.value = true;
}

async function handleSetStatus(findingId: string, status: ReviewStatus): Promise<void> {
  const ok = await review.setFindingStatus(findingId, status);
  if (ok) {
    MessagePlugin.success(status === "confirmed" ? "已确认该风险发现" : "已标记为误报");
  }
}

async function handleSaveClauseEdit(
  findingId: string,
  clauseId: string,
  text: string,
  done: (ok: boolean) => void,
): Promise<void> {
  const ok = await review.modifyClause(findingId, clauseId, text);
  done(ok);
}

async function handleAddManualFinding(
  payload: ManualFindingPayload,
  done: (ok: boolean) => void,
): Promise<void> {
  const ok = await review.addManualFinding(payload);
  done(ok);
}

async function handleNewReview(): Promise<void> {
  review.resetWorkflow();
  if (route.params.reportId) {
    await router.replace({ name: "workbench" });
  }
}

async function handleDownloadPdf(): Promise<void> {
  if (!review.report) return;
  try {
    const blob = await auth.client.downloadPdf(review.report.report_id);
    downloadBlob(blob, pdfFilename(review.report));
    MessagePlugin.success("已成功生成并下载 PDF 审查报告");
  } catch (err) {
    review.error = err instanceof Error ? err.message : "下载 PDF 报告失败";
  }
}

async function handleDownloadModified(): Promise<void> {
  if (!review.report) return;
  try {
    const blob = await auth.client.downloadModifiedContract(review.report.report_id);
    downloadBlob(blob, modifiedContractFilename(review.report));
    MessagePlugin.success("已成功生成并下载合同修改稿");
  } catch (err) {
    review.error = err instanceof Error ? err.message : "导出合同修改稿失败";
  }
}

async function handleDownloadReport(format: "markdown" | "docx"): Promise<void> {
  if (!review.report) return;
  try {
    const blob = await auth.client.downloadReport(review.report.report_id, format);
    downloadBlob(blob, `${review.report.report_id}.${format === "markdown" ? "md" : "docx"}`);
    MessagePlugin.success(`已导出审查报告 (${format === "markdown" ? "Markdown" : "Word"})`);
  } catch (err) {
    review.error = err instanceof Error ? err.message : "导出审查报告失败";
  }
}
</script>

<style scoped>
.workbench-split-panes {
  display: grid;
  grid-template-columns: minmax(0, 1.12fr) minmax(0, 0.95fr);
  gap: 16px;
  align-items: stretch;
}

@media (max-width: 860px) {
  .workbench-split-panes {
    grid-template-columns: 1fr;
  }
}
</style>

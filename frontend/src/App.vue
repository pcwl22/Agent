<!--
  Root application container.
  Owns API state, cross-page orchestration, and delegates UI sections to focused components.
-->
<template>
  <main class="app-shell">
    <AppSidebar :active-menu="activeMenu" @select-menu="activeMenu = $event" />

    <section class="workspace">
      <WorkspaceHeader
        v-if="activeMenu === 'workbench'"
        :report="report"
        @new-review="startNewReview"
        @download-pdf="downloadPdf"
      />
      <section v-else class="detail-header">
        <div class="breadcrumb">合同审查 / {{ pageTitle }}</div>
        <div class="detail-header-main">
          <div class="detail-title">
            <span class="status-tag active">{{ pageStatus }}</span>
            <h2>{{ pageTitle }}</h2>
            <p>{{ pageDescription }}</p>
          </div>
        </div>
      </section>

      <section v-if="error" class="notice error" role="alert">{{ error }}</section>
      <section v-if="busy" class="notice" role="status">正在处理合同，请稍候...</section>

      <template v-if="activeMenu === 'workbench'">
        <template v-if="report">
          <SummaryBand :report="report" />

          <section class="review-layout" aria-label="审查工作台">
            <DocumentPane :report="report" :clause-risk="clauseRisk" />
            <FindingsPane
              v-model:risk-filter="riskFilter"
              v-model:status-filter="statusFilter"
              :findings="filteredFindings"
              :total-findings="report.findings.length"
              @set-status="setStatus"
            />
          </section>

          <TracePanel :trace="report.trace" />
        </template>

        <UploadReviewPage
          v-else
          :selected-file-name="selectedFileName"
          :can-review="Boolean(selectedFile)"
          :busy="busy"
          :job="job"
          :model-label="reviewModelLabel"
          @file-selected="selectedFile = $event"
          @run-review="runReview"
          @submit-job="submitJob"
          @refresh-job="refreshJob"
          @open-report="loadReportFromArchive"
        />
      </template>

      <ReportsArchivePage
        v-else-if="activeMenu === 'reports'"
        :reports="reports"
        :active-report-id="report?.report_id"
        @refresh-reports="refreshReports"
        @load-report="loadReportFromArchive"
      />

      <RulesModelPage
        v-else-if="activeMenu === 'rules'"
        v-model:selected-model="reviewModel"
        :health="health"
      />

      <SystemSettingsPage
        v-else
        v-model:api-base="apiBase"
        v-model:api-key="apiKey"
        :health="health"
        @save-settings="saveSettings"
        @refresh-health="refreshHealth"
      />
    </section>
  </main>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ApiClient } from "./api";
import AppSidebar from "./components/AppSidebar.vue";
import DocumentPane from "./components/DocumentPane.vue";
import FindingsPane from "./components/FindingsPane.vue";
import ReportsArchivePage from "./components/ReportsArchivePage.vue";
import RulesModelPage from "./components/RulesModelPage.vue";
import SummaryBand from "./components/SummaryBand.vue";
import SystemSettingsPage from "./components/SystemSettingsPage.vue";
import TracePanel from "./components/TracePanel.vue";
import UploadReviewPage from "./components/UploadReviewPage.vue";
import WorkspaceHeader from "./components/WorkspaceHeader.vue";
import { clauseRiskMap, filterFindings, pdfFilename } from "./utils";
import type {
  HealthResponse,
  ReportListItem,
  ReviewJob,
  ReviewModelMode,
  ReviewReport,
  ReviewStatus,
  RiskLevel,
  SidebarMenuKey,
} from "./types";

const apiBase = ref(localStorage.getItem("contract-agent-api-base") || "http://127.0.0.1:18080");
const apiKey = ref(localStorage.getItem("contract-agent-api-key") || "");
const health = ref<HealthResponse | null>(null);
const reports = ref<ReportListItem[]>([]);
const report = ref<ReviewReport | null>(null);
const job = ref<ReviewJob | null>(null);
const selectedFile = ref<File | null>(null);
const busy = ref(false);
const error = ref("");
const riskFilter = ref<RiskLevel | "all">("all");
const statusFilter = ref<ReviewStatus | "all">("all");
const activeMenu = ref<SidebarMenuKey>("workbench");
const reviewModel = ref<ReviewModelMode>(
  (localStorage.getItem("contract-agent-review-model") as ReviewModelMode | null) || "span",
);

const client = computed(() => new ApiClient(apiBase.value, apiKey.value));
const clauseRisk = computed(() => (report.value ? clauseRiskMap(report.value) : {}));
const selectedFileName = computed(() => selectedFile.value?.name ?? "选择合同文件");
const useSpanExtraction = computed(() => reviewModel.value === "span");
const reviewModelLabel = computed(() => (useSpanExtraction.value ? "Span 抽取模型" : "标准审查"));
const filteredFindings = computed(() => {
  if (!report.value) return [];
  return filterFindings(
    report.value.findings,
    riskFilter.value === "all" ? null : new Set([riskFilter.value]),
    statusFilter.value === "all" ? null : new Set([statusFilter.value]),
  );
});

const pageTitle = computed(() => {
  if (activeMenu.value === "reports") return "报告归档";
  if (activeMenu.value === "rules") return "规则模型";
  return "系统设置";
});

const pageStatus = computed(() => {
  if (activeMenu.value === "reports") return "可追溯";
  if (activeMenu.value === "rules") return "可配置";
  return health.value ? "已连接" : "待检测";
});

const pageDescription = computed(() => {
  if (activeMenu.value === "reports") return "集中查看已持久化的合同审查报告，快速回到复核现场。";
  if (activeMenu.value === "rules") return "维护规则、模型抽取与 CUAD 评估，提升合同风险覆盖率。";
  return "管理后端 API、认证密钥、持久化存储和 AI 能力连接状态。";
});

function saveSettings() {
  localStorage.setItem("contract-agent-api-base", apiBase.value);
  localStorage.setItem("contract-agent-api-key", apiKey.value);
  localStorage.setItem("contract-agent-review-model", reviewModel.value);
}

async function refreshHealth() {
  error.value = "";
  try {
    health.value = await client.value.health();
  } catch {
    health.value = null;
  }
}

async function refreshReports() {
  reports.value = await client.value.listReports();
}

async function loadReport(reportId: string) {
  busy.value = true;
  error.value = "";
  try {
    report.value = await client.value.getReport(reportId);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "加载报告失败";
  } finally {
    busy.value = false;
  }
}

async function loadReportFromArchive(reportId: string) {
  await loadReport(reportId);
  activeMenu.value = "workbench";
}

function startNewReview() {
  report.value = null;
  job.value = null;
  selectedFile.value = null;
  error.value = "";
  activeMenu.value = "workbench";
}

async function runReview() {
  if (!selectedFile.value) return;
  busy.value = true;
  error.value = "";
  try {
    report.value = await client.value.review(selectedFile.value, useSpanExtraction.value);
    activeMenu.value = "workbench";
    await refreshReports();
  } catch (err) {
    error.value = err instanceof Error ? err.message : "审查失败";
  } finally {
    busy.value = false;
  }
}

async function submitJob() {
  if (!selectedFile.value) return;
  busy.value = true;
  error.value = "";
  try {
    job.value = await client.value.createReviewJob(selectedFile.value, useSpanExtraction.value);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "任务提交失败";
  } finally {
    busy.value = false;
  }
}

async function refreshJob() {
  if (!job.value) return;
  const nextJob = await client.value.getReviewJob(job.value.job_id);
  job.value = nextJob;
  if (nextJob.status === "succeeded" && nextJob.report_id) {
    await loadReportFromArchive(nextJob.report_id);
    await refreshReports();
  }
}

async function setStatus(findingId: string, status: ReviewStatus) {
  if (!report.value) return;
  report.value = await client.value.updateFindingStatus(report.value.report_id, findingId, status);
}

async function downloadPdf() {
  if (!report.value) return;
  const blob = await client.value.downloadPdf(report.value.report_id);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = pdfFilename(report.value);
  link.click();
  URL.revokeObjectURL(url);
}

onMounted(async () => {
  await refreshHealth();
  await refreshReports();
});
</script>

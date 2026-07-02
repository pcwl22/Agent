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
      <section v-if="reviewProgress.active" class="review-progress" role="status" aria-live="polite">
        <div class="progress-head">
          <strong>{{ reviewProgress.title }}</strong>
          <span>{{ reviewProgress.percent }}%</span>
        </div>
        <div class="progress-track">
          <span :style="{ width: `${reviewProgress.percent}%` }"></span>
        </div>
        <ol class="progress-steps">
          <li
            v-for="step in reviewProgress.steps"
            :key="step.key"
            :class="{ done: step.done, active: step.key === reviewProgress.current }"
          >
            {{ step.label }}
          </li>
        </ol>
      </section>
      <section v-if="busy" class="notice" role="status">正在处理合同，请稍候...</section>

      <template v-if="activeMenu === 'workbench'">
        <template v-if="report">
          <SummaryBand :report="report" />

          <section class="review-layout" aria-label="审查工作台">
            <DocumentPane
              :report="report"
              :clause-risk="clauseRisk"
              :active-finding-id="activeFindingId"
              :focus-token="findingFocusToken"
            />
            <FindingsPane
              v-model:risk-filter="riskFilter"
              v-model:status-filter="statusFilter"
              :active-finding-id="activeFindingId"
              :findings="filteredFindings"
              :clauses="report.clauses"
              :total-findings="report.findings.length"
              @select-finding="selectFinding"
              @set-status="setStatus"
              @modify-clause="modifyClause"
            />
          </section>

          <TracePanel :trace="report.trace" />
        </template>

        <UploadReviewPage
          :key="uploadSessionKey"
          v-else
          :selected-file-name="selectedFileName"
          :can-review="Boolean(selectedFile)"
          :busy="busy"
          :job="job"
          :model-label="reviewModelLabel"
          @file-selected="selectFileForReview"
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
        @delete-report="deleteReportFromArchive"
      />

      <RulesModelPage
        v-else-if="rulesPageActive"
        v-model:selected-model="reviewModel"
        :api-base="apiBase"
        :api-key="apiKey"
        :health="health"
        :active-section="activeRulesSection"
      />

      <SystemSettingsPage
        v-else
        v-model:api-base="apiBase"
        v-model:api-key="apiKey"
        :health="health"
        :security-policy="securityPolicy"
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
  SecurityPolicy,
  SidebarMenuKey,
} from "./types";

const apiBase = ref(localStorage.getItem("contract-agent-api-base") || "http://127.0.0.1:18080");
const apiKey = ref(localStorage.getItem("contract-agent-api-key") || "");
const health = ref<HealthResponse | null>(null);
const securityPolicy = ref<SecurityPolicy | null>(null);
const reports = ref<ReportListItem[]>([]);
const report = ref<ReviewReport | null>(null);
const job = ref<ReviewJob | null>(null);
const selectedFile = ref<File | null>(null);
const uploadSessionKey = ref(0);
const busy = ref(false);
const error = ref("");
const progressTimers: number[] = [];
const reviewProgress = ref({
  active: false,
  title: "准备审查",
  current: "upload",
  percent: 0,
  steps: [
    { key: "upload", label: "读取文件", done: false },
    { key: "parse", label: "解析条款", done: false },
    { key: "rules", label: "规则检测", done: false },
    { key: "span", label: "模型抽取", done: false },
    { key: "report", label: "生成报告", done: false },
  ],
});const riskFilter = ref<RiskLevel | "all">("all");
const statusFilter = ref<ReviewStatus | "all">("all");
const activeMenu = ref<SidebarMenuKey>("workbench");
const activeFindingId = ref<string | null>(null);
const findingFocusToken = ref(0);
const reviewModel = ref<ReviewModelMode>(
  (localStorage.getItem("contract-agent-review-model") as ReviewModelMode | null) || "span",
);

const client = computed(() => new ApiClient(apiBase.value, apiKey.value));
const clauseRisk = computed(() => (report.value ? clauseRiskMap(report.value) : {}));
const selectedFileName = computed(() => selectedFile.value?.name ?? "选择合同文件");
const useSpanExtraction = computed(() => reviewModel.value === "span");
const reviewModelLabel = computed(() => (useSpanExtraction.value ? "Span 抽取模型" : "标准审查"));
const progressMessage = computed(() =>
  reviewProgress.value.active ? reviewProgress.value.title : "正在处理合同，请稍候...",
);
const rulesPageActive = computed(() => activeMenu.value.startsWith("rules-"));
const activeRulesSection = computed<"library" | "span" | "evaluation">(() => {
  if (activeMenu.value === "rules-library") return "library";
  if (activeMenu.value === "rules-evaluation") return "evaluation";
  return "span";
});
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
  if (activeMenu.value === "rules-library") return "规则库管理";
  if (activeMenu.value === "rules-span") return "Span 抽取模型";
  if (activeMenu.value === "rules-evaluation") return "评估仪表盘";
  return "系统设置";
});

const pageStatus = computed(() => {
  if (activeMenu.value === "reports") return "可追溯";
  if (rulesPageActive.value) return "可配置";
  return health.value ? "已连接" : "待检测";
});

const pageDescription = computed(() => {
  if (activeMenu.value === "reports") return "集中查看已持久化的合同审查报告，快速回到复核现场。";
  if (activeMenu.value === "rules-library") return "查看、启停、编辑和测试当前运行时规则库。";
  if (activeMenu.value === "rules-span") return "查看 Span 抽取 provider、本地模型和审查默认策略。";
  if (activeMenu.value === "rules-evaluation") return "用样本评估观察召回、漏报、违规命中和 CUAD 接入状态。";
  return "管理后端 API、认证密钥、持久化存储和 AI 能力连接状态。";
});

function saveSettings() {
  localStorage.setItem("contract-agent-api-base", apiBase.value);
  localStorage.setItem("contract-agent-api-key", apiKey.value);
  localStorage.setItem("contract-agent-review-model", reviewModel.value);
}

function resetProgress() {
  clearProgressTimers();
  reviewProgress.value = {
    active: false,
    title: "准备审查",
    current: "upload",
    percent: 0,
    steps: reviewProgress.value.steps.map((step) => ({ ...step, done: false })),
  };
}

function startReviewProgress(mode: "sync" | "job") {
  clearProgressTimers();
  setProgress("upload", 8, mode === "job" ? "正在提交后台审查任务" : "正在上传合同");
  progressTimers.push(window.setTimeout(() => setProgress("parse", 26, "正在解析合同条款"), 350));
  progressTimers.push(window.setTimeout(() => setProgress("rules", 48, "正在执行规则检测"), 900));
  progressTimers.push(window.setTimeout(() => setProgress("span", 72, "正在抽取模型证据"), 1500));
  progressTimers.push(window.setTimeout(() => setProgress("report", 88, "正在生成审查报告"), 2400));
}

function clearProgressTimers() {
  while (progressTimers.length) {
    const timer = progressTimers.pop();
    if (timer !== undefined) window.clearTimeout(timer);
  }
}

function setProgress(current: string, percent: number, title: string) {
  reviewProgress.value = {
    active: true,
    title,
    current,
    percent,
    steps: reviewProgress.value.steps.map((step) => ({
      ...step,
      done: progressOrder(step.key) < progressOrder(current),
    })),
  };
}

function finishProgress(title = "审查完成") {
  reviewProgress.value = {
    active: true,
    title,
    current: "report",
    percent: 100,
    steps: reviewProgress.value.steps.map((step) => ({ ...step, done: true })),
  };
  window.setTimeout(resetProgress, 1200);
}

function progressOrder(key: string): number {
  return ["upload", "parse", "rules", "span", "report"].indexOf(key);
}

function selectFileForReview(file: File | null) {
  selectedFile.value = file;
  job.value = null;
  error.value = "";
  resetProgress();
}

function selectFinding(findingId: string) {
  activeFindingId.value = findingId;
  findingFocusToken.value += 1;
}

async function refreshHealth() {
  error.value = "";
  try {
    health.value = await client.value.health();
  } catch {
    health.value = null;
  }
  try {
    securityPolicy.value = await client.value.securityPolicy();
  } catch {
    securityPolicy.value = null;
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
    activeFindingId.value = report.value.findings[0]?.id ?? null;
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

async function deleteReportFromArchive(reportId: string) {
  busy.value = true;
  error.value = "";
  reports.value = reports.value.filter((item) => item.report_id !== reportId);
  try {
    await client.value.deleteReport(reportId);
    if (report.value?.report_id === reportId) {
      report.value = null;
      activeFindingId.value = null;
    }
    await refreshReports();
  } catch (err) {
    error.value = err instanceof Error ? err.message : "删除报告失败";
    await refreshReports();
  } finally {
    busy.value = false;
  }
}

function startNewReview() {
  report.value = null;
  job.value = null;
  selectedFile.value = null;
  activeFindingId.value = null;
  error.value = "";
  uploadSessionKey.value += 1;
  resetProgress();
  activeMenu.value = "workbench";
}

async function runReview() {
  if (!selectedFile.value) return;
  busy.value = true;
  error.value = "";
  startReviewProgress("sync");
  try {
    report.value = await client.value.review(selectedFile.value, useSpanExtraction.value);
    activeFindingId.value = report.value.findings[0]?.id ?? null;
    activeMenu.value = "workbench";
    await refreshReports();
    finishProgress("审查完成");
  } catch (err) {
    error.value = err instanceof Error ? err.message : "审查失败";
    resetProgress();
  } finally {
    busy.value = false;
  }
}

async function submitJob() {
  if (!selectedFile.value) return;
  busy.value = true;
  error.value = "";
  startReviewProgress("job");
  try {
    job.value = await client.value.createReviewJob(selectedFile.value, useSpanExtraction.value);
    setProgress("rules", 45, "后台任务已提交，等待执行");
  } catch (err) {
    error.value = err instanceof Error ? err.message : "任务提交失败";
    resetProgress();
  } finally {
    busy.value = false;
  }
}

async function refreshJob() {
  if (!job.value) return;
  const nextJob = await client.value.getReviewJob(job.value.job_id);
  job.value = nextJob;
  if (nextJob.status === "queued") setProgress("upload", 18, "后台任务排队中");
  if (nextJob.status === "running") setProgress("span", 72, "后台任务审查中");
  if (nextJob.status === "succeeded" && nextJob.report_id) {
    finishProgress("后台审查完成");
    await loadReportFromArchive(nextJob.report_id);
    await refreshReports();
  } else if (nextJob.status === "failed") {
    error.value = nextJob.error || "后台审查失败";
    resetProgress();
  }
}

async function setStatus(findingId: string, status: ReviewStatus) {
  if (!report.value) return;
  error.value = "";
  try {
    report.value = await client.value.updateFindingStatus(report.value.report_id, findingId, status);
    await refreshReports();
  } catch (err) {
    error.value = err instanceof Error ? err.message : "更新复核状态失败";
  }
}

async function modifyClause(findingId: string, clauseId: string, text: string) {
  if (!report.value) return;
  error.value = "";
  try {
    report.value = await client.value.updateClauseText(report.value.report_id, clauseId, text, findingId);
    activeFindingId.value = findingId;
    await refreshReports();
  } catch (err) {
    error.value = err instanceof Error ? err.message : "修改合同内容失败";
  }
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


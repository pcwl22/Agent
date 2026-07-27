<!--
  Root application container.
  Owns API state, cross-page orchestration, and delegates UI sections to focused components.
-->
<template>
  <main class="app-shell">
    <AppSidebar :active-menu="activeMenu" :identity="identity" @select-menu="selectMenu" />

    <section class="workspace">
      <WorkspaceHeader
        v-if="activeMenu === 'workbench'"
        :report="report"
        @new-review="startNewReview"
        @download-pdf="downloadPdf"
        @download-modified-contract="downloadModifiedContract"
      />
      <section v-else-if="!rulesPageActive" class="detail-header">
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

      <RouterView v-slot="{ Component }">
        <component
          :is="Component"
          v-if="activeMenu === 'workbench'"
          v-model:risk-filter="riskFilter"
          v-model:status-filter="statusFilter"
          v-model:review-perspective="reviewPerspective"
          :report="report"
          :clause-risk="clauseRisk"
          :active-finding-id="activeFindingId"
          :focus-token="findingFocusToken"
          :findings="filteredFindings"
          :total-findings="paneFindings.length"
          :upload-session-key="uploadSessionKey"
          :selected-file-name="selectedFileName"
          :can-review="Boolean(selectedFile)"
          :busy="busy"
          :job="job"
          @select-finding="selectFinding"
          @set-status="setStatus"
          @modify-clause="modifyClause"
          @add-finding="addManualFinding"
          @file-selected="selectFileForReview"
          @run-review="runReview"
          @submit-job="submitJob"
          @refresh-job="refreshJob"
          @retry-job="retryJob"
          @open-report="loadReportFromArchive"
        />
        <component
          :is="Component"
          v-else-if="activeMenu === 'reports'"
          :reports="reports"
          :has-more="reportsHasMore"
          :active-report-id="report?.report_id"
          @refresh-reports="refreshReportsFromUi"
          @load-more="loadMoreReports"
          @load-report="loadReportFromArchive"
          @delete-report="deleteReportFromArchive"
        />
        <component
          :is="Component"
          v-else-if="rulesPageActive"
          :health="health"
          :identity="identity"
          :active-section="activeRulesSection"
          :feedback-refresh-token="feedbackRefreshToken"
          @open-iteration="openIterationConsole"
          @navigate-rules-section="navigateRulesSection"
        />
        <component
          :is="Component"
          v-else-if="activeMenu === 'iterations'"
          :health="health"
          :identity="identity"
          :preferred-iteration-id="preferredIterationId"
        />
        <component
          :is="Component"
          v-else
          v-model:api-base="apiBase"
          :identity="identity"
          :login-busy="loginBusy"
          :health="health"
          :connection-error="connectionError"
          :security-policy="securityPolicy"
          @save-settings="saveSettings"
          @refresh-health="refreshHealth"
          @login="login"
          @logout="logout"
        />
      </RouterView>
    </section>
  </main>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, provide, ref } from "vue";
import { START_LOCATION, useRoute, useRouter } from "vue-router";
import { ApiClient } from "./api";
import AppSidebar from "./components/AppSidebar.vue";
import { canAccessMenu, createNavigationScope, planMenuNavigation } from "./navigationPolicy";
import { menuForRoute, routeForMenu } from "./router";
import WorkspaceHeader from "./components/WorkspaceHeader.vue";
import { useConnectionStatus } from "./useConnectionStatus";
import { useReviewProgress } from "./useReviewProgress";
import { clauseRiskMap, filterFindings, modifiedContractFilename, pdfFilename } from "./utils";
import type {
  ManualFindingPayload,
  ReportListItem,
  ReviewJob,
  ReviewPerspective,
  ReviewReport,
  ReviewStatus,
  RiskLevel,
  SidebarMenuKey,
} from "./types";
import { normalizeReviewPerspective } from "./reviewPerspective";

const apiBase = ref(
  localStorage.getItem("contract-agent-api-base") || import.meta.env.VITE_API_BASE || "/api",
);
const {
  health,
  securityPolicy,
  identity,
  error: connectionError,
  refreshHealth: refreshConnectionHealth,
} = useConnectionStatus(
  apiBase,
  (base) => new ApiClient(base),
);
const reports = ref<ReportListItem[]>([]);
const reportsHasMore = ref(false);
const reportsNextCursor = ref<string | null>(null);
const REPORT_PAGE_SIZE = 50;
const report = ref<ReviewReport | null>(null);
const job = ref<ReviewJob | null>(null);
const selectedFile = ref<File | null>(null);
const uploadSessionKey = ref(0);
const busy = ref(false);
const error = ref("");
const navigationScope = createNavigationScope();
const {
  reviewProgress,
  resetProgress,
  startReviewProgress,
  setProgress,
  finishProgress,
} = useReviewProgress();
const riskFilter = ref<RiskLevel | "all">("all");
const statusFilter = ref<ReviewStatus | "all">("all");
const route = useRoute();
const router = useRouter();
// The URL is the single source of truth for navigation.
const activeMenu = computed<SidebarMenuKey>(() => menuForRoute(route));
const activeFindingId = ref<string | null>(null);
const findingFocusToken = ref(0);
const feedbackRefreshToken = ref(0);
const preferredIterationId = ref<string | null>(null);
const reviewPerspective = ref<ReviewPerspective>(
  normalizeReviewPerspective(localStorage.getItem("contract-agent-review-perspective")),
);
let jobPollTimer: ReturnType<typeof setTimeout> | null = null;
let jobPollAbort: AbortController | null = null;
let jobRefreshInFlight = false;
let jobPollFailures = 0;
let reviewJobIdempotencyKey: string | null = null;

const client = computed(() => new ApiClient(apiBase.value));
// Single shared ApiClient: child pages inject this ComputedRef so every request
// uses the current API base and browser session cookie.
provide("apiClient", client);
const loginBusy = ref(false);
const clauseRisk = computed(() => (report.value ? clauseRiskMap(report.value) : {}));
const selectedFileName = computed(() => selectedFile.value?.name ?? "选择合同文件");
const progressMessage = computed(() =>
  reviewProgress.value.active ? reviewProgress.value.title : "正在处理合同，请稍候...",
);
const rulesPageActive = computed(() => activeMenu.value.startsWith("rules-"));
const activeRulesSection = computed<
  "library" | "test" | "candidates" | "real-samples" | "feedback" | "coverage" | "evaluation"
>(() => {
  if (activeMenu.value === "rules-library") return "library";
  if (activeMenu.value === "rules-test") return "test";
  if (activeMenu.value === "rules-candidates") return "candidates";
  if (activeMenu.value === "rules-real-samples") return "real-samples";
  if (activeMenu.value === "rules-feedback") return "feedback";
  if (activeMenu.value === "rules-coverage") return "coverage";
  if (activeMenu.value === "rules-evaluation") return "evaluation";
  return "library";
});
const paneFindings = computed(() => report.value?.findings ?? []);

const filteredFindings = computed(() => {
  return filterFindings(
    paneFindings.value,
    riskFilter.value === "all" ? null : new Set([riskFilter.value]),
    statusFilter.value === "all" ? null : new Set([statusFilter.value]),
  );
});

const pageTitle = computed(() => {
  if (activeMenu.value === "reports") return "报告归档";
  if (activeMenu.value === "rules-library") return "规则库管理";
  if (activeMenu.value === "rules-test") return "测试文本";
  if (activeMenu.value === "rules-candidates") return "规则候选队列";
  if (activeMenu.value === "rules-real-samples") return "真实样本验证";
  if (activeMenu.value === "rules-feedback") return "人工反馈沉淀";
  if (activeMenu.value === "rules-coverage") return "覆盖矩阵";
  if (activeMenu.value === "rules-evaluation") return "评估仪表盘";
  if (activeMenu.value === "iterations") return "迭代控制台";
  return "系统设置";
});

const pageStatus = computed(() => {
  if (activeMenu.value === "reports") return "可追溯";
  if (rulesPageActive.value) return "可配置";
  if (!health.value) return "待检测";
  return health.value.rules_ready ? "已连接" : "规则未就绪";
});

const pageDescription = computed(() => {
  if (activeMenu.value === "reports") return "集中查看已持久化的合同审查报告，快速回到复核现场。";
  if (activeMenu.value === "rules-library") return "查看、启停、编辑和分类管理当前运行时规则库。";
  if (activeMenu.value === "rules-test") return "粘贴合同条款文本，快速验证当前运行时规则命中情况。";
  if (activeMenu.value === "rules-candidates") return "查看人工反馈沉淀出的规则候选，作为后续采纳或驳回依据。";
  if (activeMenu.value === "rules-real-samples") return "登记脱敏真实合同片段，持续验证规则在真实场景里的稳定性。";
  if (activeMenu.value === "rules-feedback") return "把确认、忽略和修复结果沉淀成真实样本或规则候选。";
  if (activeMenu.value === "rules-coverage") return "按风险主题查看当前检测来源和下一步补强方向。";
  if (activeMenu.value === "rules-evaluation") return "用样本评估观察召回、漏报、违规命中和规则稳定性。";
  if (activeMenu.value === "iterations") return "查看隔离评估、质量门禁、人工审批、原子晋级和生产回滚的完整轨迹。";
  return "管理用户登录、后端连接、持久化存储和 AI 能力状态。";
});

function saveSettings() {
  localStorage.setItem("contract-agent-api-base", apiBase.value);
  localStorage.setItem("contract-agent-review-perspective", reviewPerspective.value);
}

async function login(username: string, password: string) {
  loginBusy.value = true;
  error.value = "";
  try {
    await client.value.login(username, password);
    await refreshHealth();
    await router.replace(routeForMenu("workbench"));
  } catch (err) {
    error.value = err instanceof Error ? err.message : "登录失败，请检查用户名和密码";
  } finally {
    loginBusy.value = false;
  }
}

async function logout() {
  try {
    await client.value.logout();
  } finally {
    stopJobPolling();
    identity.value = null;
    health.value = null;
    securityPolicy.value = null;
    report.value = null;
    job.value = null;
    selectedFile.value = null;
    reviewJobIdempotencyKey = null;
    reports.value = [];
    reportsNextCursor.value = null;
    error.value = "";
    await router.replace(routeForMenu("settings"));
  }
}

function beginGlobalOperation(): number {
  const scopeToken = navigationScope.current();
  error.value = "";
  return scopeToken;
}

function showGlobalError(scopeToken: number, message: string) {
  if (navigationScope.accepts(scopeToken)) error.value = message;
}

// Route changes (sidebar pushes, deep links, browser back/forward) own the
// navigation-scope cleanup that transitionMenu used to perform: bump the scope
// token so late async errors from the page we left are dropped, clear the
// global error banner, and refresh the archive when entering the reports page.
router.afterEach((to, from) => {
  if (from === START_LOCATION) return; // initial load: onMounted already fetches
  const plan = planMenuNavigation(menuForRoute(from), menuForRoute(to));
  if (!plan.changed) return;
  navigationScope.advance();
  if (plan.clearError) error.value = "";
  if (plan.refreshReports) void refreshReports(navigationScope.current());
});

async function selectMenu(nextMenu: SidebarMenuKey) {
  await router.push(routeForMenu(nextMenu));
}

async function refreshHealth() {
  beginGlobalOperation();
  await refreshConnectionHealth();
  if (!canAccessMenu(identity.value, activeMenu.value)) {
    await router.replace(routeForMenu("settings"));
  }
}

function stopJobPolling() {
  if (jobPollTimer !== null) {
    clearTimeout(jobPollTimer);
    jobPollTimer = null;
  }
  jobPollAbort?.abort();
  jobPollAbort = null;
  jobPollFailures = 0;
}

function scheduleJobPolling(delayMs = 1_500) {
  if (!job.value || !["queued", "running"].includes(job.value.status)) return;
  if (jobPollTimer !== null) clearTimeout(jobPollTimer);
  jobPollTimer = setTimeout(() => {
    jobPollTimer = null;
    void refreshJob(true);
  }, delayMs);
}

function selectFileForReview(file: File | null) {
  stopJobPolling();
  selectedFile.value = file;
  job.value = null;
  reviewJobIdempotencyKey = null;
  error.value = "";
  resetProgress();
}

function selectFinding(findingId: string) {
  activeFindingId.value = findingId;
  findingFocusToken.value += 1;
}

async function refreshReports(scopeToken = navigationScope.current()) {
  try {
    const page = await client.value.listReports(REPORT_PAGE_SIZE);
    reports.value = page.items;
    reportsHasMore.value = page.has_more;
    reportsNextCursor.value = page.next_cursor ?? null;
  } catch (err) {
    showGlobalError(
      scopeToken,
      err instanceof Error ? `加载报告列表失败：${err.message}` : "加载报告列表失败",
    );
  }
}

async function loadMoreReports() {
  const scopeToken = navigationScope.current();
  try {
    const page = await client.value.listReports(REPORT_PAGE_SIZE, reportsNextCursor.value);
    const existing = new Set(reports.value.map((item) => item.report_id));
    reports.value.push(...page.items.filter((item) => !existing.has(item.report_id)));
    reportsHasMore.value = page.has_more;
    reportsNextCursor.value = page.next_cursor ?? null;
  } catch (err) {
    showGlobalError(
      scopeToken,
      err instanceof Error ? `加载更多报告失败：${err.message}` : "加载更多报告失败",
    );
  }
}

async function refreshReportsFromUi() {
  const scopeToken = beginGlobalOperation();
  await refreshReports(scopeToken);
}

async function loadReport(reportId: string): Promise<boolean> {
  const scopeToken = beginGlobalOperation();
  busy.value = true;
  try {
    report.value = await client.value.getReport(reportId);
    activeFindingId.value = report.value.findings[0]?.id ?? null;
    return true;
  } catch (err) {
    showGlobalError(scopeToken, err instanceof Error ? err.message : "加载报告失败");
    return false;
  } finally {
    busy.value = false;
  }
}

async function loadReportFromArchive(reportId: string) {
  if (await loadReport(reportId)) await router.push(routeForMenu("workbench"));
}

async function deleteReportFromArchive(reportId: string) {
  const scopeToken = beginGlobalOperation();
  busy.value = true;
  reports.value = reports.value.filter((item) => item.report_id !== reportId);
  try {
    await client.value.deleteReport(reportId);
    if (report.value?.report_id === reportId) {
      report.value = null;
      activeFindingId.value = null;
    }
    await refreshReports(scopeToken);
  } catch (err) {
    showGlobalError(scopeToken, err instanceof Error ? err.message : "删除报告失败");
    await refreshReports(scopeToken);
  } finally {
    busy.value = false;
  }
}

function startNewReview() {
  stopJobPolling();
  report.value = null;
  job.value = null;
  selectedFile.value = null;
  reviewJobIdempotencyKey = null;
  activeFindingId.value = null;
  error.value = "";
  uploadSessionKey.value += 1;
  resetProgress();
  void router.push(routeForMenu("workbench"));
}

async function runReview() {
  if (!selectedFile.value) return;
  const scopeToken = beginGlobalOperation();
  stopJobPolling();
  busy.value = true;
  startReviewProgress("sync");
  try {
    localStorage.setItem("contract-agent-review-perspective", reviewPerspective.value);
    report.value = await client.value.review(
      selectedFile.value,
      false,
      reviewPerspective.value,
    );
    activeFindingId.value = report.value.findings[0]?.id ?? null;
    await router.push(routeForMenu("workbench"));
    await refreshReports(navigationScope.current());
    finishProgress("审查完成");
  } catch (err) {
    showGlobalError(scopeToken, err instanceof Error ? err.message : "审查失败");
    resetProgress();
  } finally {
    busy.value = false;
  }
}

async function submitJob() {
  if (!selectedFile.value) return;
  const scopeToken = beginGlobalOperation();
  stopJobPolling();
  busy.value = true;
  startReviewProgress("job");
  try {
    localStorage.setItem("contract-agent-review-perspective", reviewPerspective.value);
    reviewJobIdempotencyKey ||= crypto.randomUUID();
    job.value = await client.value.createReviewJob(
      selectedFile.value,
      false,
      reviewPerspective.value,
      undefined,
      reviewJobIdempotencyKey,
    );
    setProgress("rules", 45, "后台任务已提交，等待执行");
    scheduleJobPolling(800);
  } catch (err) {
    showGlobalError(scopeToken, err instanceof Error ? err.message : "任务提交失败");
    resetProgress();
  } finally {
    busy.value = false;
  }
}

async function refreshJob(fromPoll = false) {
  if (!job.value || jobRefreshInFlight) return;
  const scopeToken = navigationScope.current();
  const jobId = job.value.job_id;
  jobRefreshInFlight = true;
  jobPollAbort = new AbortController();
  let nextPollDelay: number | null = null;
  try {
    const nextJob = await client.value.getReviewJob(jobId, jobPollAbort.signal);
    if (job.value?.job_id !== jobId) return;
    job.value = nextJob;
    jobPollFailures = 0;
    if (nextJob.status === "queued") {
      setProgress(
        "upload",
        18,
        nextJob.attempts > 0 ? "后台任务等待重试（自动刷新）" : "后台任务排队中（自动刷新）",
      );
      nextPollDelay = 1_500;
    }
    if (nextJob.status === "running") {
      setProgress("llm", 72, "后台任务审查中（自动刷新）");
      nextPollDelay = 2_000;
    }
    if (nextJob.status === "succeeded" && nextJob.report_id) {
      stopJobPolling();
      finishProgress("后台审查完成");
      await loadReportFromArchive(nextJob.report_id);
      await refreshReports(navigationScope.current());
    } else if (nextJob.status === "failed") {
      stopJobPolling();
      showGlobalError(scopeToken, nextJob.error || "后台审查失败");
      resetProgress();
    } else if (nextJob.status === "dead_letter") {
      stopJobPolling();
      showGlobalError(scopeToken, nextJob.error || "后台任务多次重试后仍失败");
      resetProgress();
    }
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") return;
    showGlobalError(
      scopeToken,
      err instanceof Error ? `刷新后台任务失败：${err.message}` : "刷新后台任务失败",
    );
    if (fromPoll && job.value?.job_id === jobId) {
      jobPollFailures += 1;
      nextPollDelay = Math.min(10_000, 1_500 * 2 ** jobPollFailures);
    }
  } finally {
    jobRefreshInFlight = false;
    jobPollAbort = null;
    if (nextPollDelay !== null) scheduleJobPolling(nextPollDelay);
  }
}

async function setStatus(findingId: string, status: ReviewStatus) {
  if (!report.value) return;
  const scopeToken = beginGlobalOperation();
  try {
    report.value = await client.value.updateFindingStatus(
      report.value.report_id,
      findingId,
      status,
      report.value.revision,
    );
    feedbackRefreshToken.value += 1;
    await refreshReports(scopeToken);
  } catch (err) {
    showGlobalError(scopeToken, err instanceof Error ? err.message : "更新审查状态失败");
  }
}

async function modifyClause(
  findingId: string,
  clauseId: string,
  text: string,
  complete: (success: boolean) => void = () => {},
) {
  if (!report.value) {
    complete(false);
    return;
  }
  const scopeToken = beginGlobalOperation();
  try {
    report.value = await client.value.updateClauseText(
      report.value.report_id,
      clauseId,
      text,
      findingId,
      report.value.revision,
    );
    activeFindingId.value = findingId;
    feedbackRefreshToken.value += 1;
    complete(true);
    await refreshReports(scopeToken);
  } catch (err) {
    complete(false);
    showGlobalError(scopeToken, err instanceof Error ? err.message : "修改合同内容失败");
  }
}

async function addManualFinding(
  payload: ManualFindingPayload,
  complete: (success: boolean) => void = () => {},
) {
  if (!report.value) {
    complete(false);
    return;
  }
  const scopeToken = beginGlobalOperation();
  try {
    const beforeIds = new Set(report.value.findings.map((finding) => finding.id));
    report.value = await client.value.addManualFinding(
      report.value.report_id,
      payload,
      report.value.revision,
    );
    const added = report.value.findings.find((finding) => !beforeIds.has(finding.id));
    activeFindingId.value = added?.id ?? report.value.findings[report.value.findings.length - 1]?.id ?? null;
    feedbackRefreshToken.value += 1;
    complete(true);
    await refreshReports(scopeToken);
  } catch (err) {
    complete(false);
    showGlobalError(scopeToken, err instanceof Error ? err.message : "添加人工发现失败");
  }
}

async function downloadPdf() {
  if (!report.value) return;
  const scopeToken = beginGlobalOperation();
  try {
    const blob = await client.value.downloadPdf(report.value.report_id);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = pdfFilename(report.value);
    document.body.appendChild(link);
    link.click();
    link.remove();
    globalThis.setTimeout(() => URL.revokeObjectURL(url), 1_000);
  } catch (err) {
    showGlobalError(scopeToken, err instanceof Error ? err.message : "下载报告失败");
  }
}

async function downloadModifiedContract() {
  if (!report.value) return;
  const scopeToken = beginGlobalOperation();
  try {
    const blob = await client.value.downloadModifiedContract(report.value.report_id);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = modifiedContractFilename(report.value);
    document.body.appendChild(link);
    link.click();
    link.remove();
    globalThis.setTimeout(() => URL.revokeObjectURL(url), 1_000);
  } catch (err) {
    showGlobalError(scopeToken, err instanceof Error ? err.message : "导出修改稿失败");
  }
}

async function retryJob() {
  if (!job.value || job.value.status !== "dead_letter") return;
  const scopeToken = beginGlobalOperation();
  busy.value = true;
  try {
    job.value = await client.value.retryReviewJob(job.value.job_id);
    setProgress("upload", 18, "死信任务已重新入队");
    scheduleJobPolling(800);
  } catch (err) {
    showGlobalError(scopeToken, err instanceof Error ? err.message : "任务重新入队失败");
  } finally {
    busy.value = false;
  }
}

onMounted(async () => {
  await refreshHealth();
  if (identity.value?.capabilities.contract_review) await refreshReports();
});

function openIterationConsole(iterationId: string) {
  preferredIterationId.value = iterationId;
  void router.push(routeForMenu("iterations"));
}

function navigateRulesSection(section: "candidates" | "feedback") {
  void router.push(routeForMenu(section === "candidates" ? "rules-candidates" : "rules-feedback"));
}

onBeforeUnmount(stopJobPolling);
</script>

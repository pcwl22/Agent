import { computed, ref } from "vue";
import { defineStore } from "pinia";
import { ApiError } from "@/http/client";
import type {
  ManualFindingPayload,
  ReviewJob,
  ReviewPerspective,
  ReviewReport,
  ReviewStatus,
  RiskLevel,
} from "@/types";
import { clauseRiskMap, filterFindings } from "@/utils/findings";
import { useAuthStore } from "./auth";
import { useReportsStore } from "./reports";
import { useSettingsStore } from "./settings";

const STEP_ORDER = ["upload", "parse", "rules", "llm", "report"] as const;
type StepKey = (typeof STEP_ORDER)[number];

const INITIAL_STEPS: Array<{ key: StepKey; label: string; done: boolean }> = [
  { key: "upload", label: "读取文件", done: false },
  { key: "parse", label: "解析条款", done: false },
  { key: "rules", label: "规则检测", done: false },
  { key: "llm", label: "AI 初审", done: false },
  { key: "report", label: "生成报告", done: false },
];

export const useReviewStore = defineStore("review", () => {
  const auth = useAuthStore();
  const settings = useSettingsStore();
  const reportsStore = useReportsStore();

  const report = ref<ReviewReport | null>(null);
  const selectedFile = ref<File | null>(null);
  const job = ref<ReviewJob | null>(null);
  const busy = ref(false);
  const error = ref("");
  const uploadSessionKey = ref(0);

  const riskFilter = ref<RiskLevel | "all">("all");
  const statusFilter = ref<ReviewStatus | "all">("all");
  const keywordFilter = ref("");
  const activeFindingId = ref<string | null>(null);
  const focusToken = ref(0);

  const progress = ref({
    active: false,
    title: "准备审查",
    current: "upload",
    percent: 0,
    steps: INITIAL_STEPS.map((s) => ({ ...s })),
  });

  const progressTimers: number[] = [];
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let pollAbort: AbortController | null = null;
  let retryAbort: AbortController | null = null;
  let generation = 0;
  let refreshInFlight = false;
  let pollFailures = 0;
  let idempotencyKey: string | null = null;
  let keyFile: File | null = null;
  let keyPerspective: ReviewPerspective | null = null;

  const clauseRisk = computed(() => (report.value ? clauseRiskMap(report.value) : {}));
  const paneFindings = computed(() => report.value?.findings ?? []);
  const filteredFindings = computed(() =>
    filterFindings(
      paneFindings.value,
      riskFilter.value === "all" ? null : new Set([riskFilter.value]),
      statusFilter.value === "all" ? null : new Set([statusFilter.value]),
      keywordFilter.value,
    ),
  );
  const selectedFileName = computed(() => selectedFile.value?.name ?? "");

  function clearProgressTimers(): void {
    while (progressTimers.length) {
      const id = progressTimers.pop();
      if (id !== undefined) globalThis.clearTimeout(id);
    }
  }

  function setProgress(current: string, percent: number, title: string): void {
    const targetIdx = STEP_ORDER.indexOf(current as (typeof STEP_ORDER)[number]);
    progress.value = {
      active: true,
      title,
      current,
      percent,
      steps: INITIAL_STEPS.map((step) => ({
        ...step,
        done: STEP_ORDER.indexOf(step.key) < targetIdx,
      })),
    };
  }

  function startReviewProgress(mode: "sync" | "job"): void {
    clearProgressTimers();
    setProgress("upload", 10, mode === "job" ? "正在提交后台审查任务" : "正在上传合同文件");
    if (mode === "sync") {
      progressTimers.push(globalThis.setTimeout(() => setProgress("parse", 28, "正在解析合同结构与条款"), 320));
      progressTimers.push(globalThis.setTimeout(() => setProgress("rules", 50, "正在执行规则引擎扫描"), 880));
      progressTimers.push(globalThis.setTimeout(() => setProgress("llm", 74, "正在进行 AI 深度初审"), 1500));
      progressTimers.push(globalThis.setTimeout(() => setProgress("report", 90, "正在聚合生成审查报告"), 2300));
    }
  }

  function finishProgress(title = "审查完成"): void {
    clearProgressTimers();
    progress.value = {
      active: true,
      title,
      current: "report",
      percent: 100,
      steps: INITIAL_STEPS.map((step) => ({ ...step, done: true })),
    };
    progressTimers.push(globalThis.setTimeout(() => resetProgress(), 1200));
  }

  function resetProgress(): void {
    clearProgressTimers();
    progress.value = {
      active: false,
      title: "准备审查",
      current: "upload",
      percent: 0,
      steps: INITIAL_STEPS.map((step) => ({ ...step, done: false })),
    };
  }

  function stopJobPolling(): void {
    generation += 1;
    if (pollTimer !== null) globalThis.clearTimeout(pollTimer);
    pollTimer = null;
    pollAbort?.abort();
    pollAbort = null;
    if (retryAbort) {
      retryAbort.abort();
      busy.value = false;
    }
    retryAbort = null;
    refreshInFlight = false;
    pollFailures = 0;
  }

  function scheduleJobPolling(delayMs = 1_500): void {
    if (!job.value || !["queued", "running"].includes(job.value.status)) return;
    if (pollTimer !== null) globalThis.clearTimeout(pollTimer);
    pollTimer = globalThis.setTimeout(() => {
      pollTimer = null;
      void refreshJob(true);
    }, delayMs);
  }

  function selectFile(file: File | null): void {
    stopJobPolling();
    job.value = null;
    selectedFile.value = file;
    error.value = "";
    resetProgress();
  }

  function selectFinding(findingId: string | null): void {
    activeFindingId.value = findingId;
    if (findingId) focusToken.value += 1;
  }

  async function loadReport(reportId: string): Promise<boolean> {
    error.value = "";
    busy.value = true;
    try {
      report.value = await auth.client.getReport(reportId);
      activeFindingId.value = report.value.findings[0]?.id ?? null;
      return true;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "加载审查报告失败";
      return false;
    } finally {
      busy.value = false;
    }
  }

  async function runSyncReview(): Promise<ReviewReport | null> {
    if (!selectedFile.value || busy.value) return null;
    error.value = "";
    stopJobPolling();
    busy.value = true;
    startReviewProgress("sync");
    try {
      settings.persistAll();
      const created = await auth.client.review(
        selectedFile.value,
        false,
        settings.reviewPerspective,
      );
      report.value = created;
      activeFindingId.value = created.findings[0]?.id ?? null;
      finishProgress("审查完成");
      void reportsStore.refresh();
      return created;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "审查失败";
      resetProgress();
      return null;
    } finally {
      busy.value = false;
    }
  }

  async function submitBackgroundJob(): Promise<ReviewJob | null> {
    if (!selectedFile.value || busy.value) return null;
    error.value = "";
    stopJobPolling();
    busy.value = true;
    startReviewProgress("job");
    try {
      settings.persistAll();
      if (keyFile !== selectedFile.value || keyPerspective !== settings.reviewPerspective) {
        idempotencyKey = null;
        keyFile = selectedFile.value;
        keyPerspective = settings.reviewPerspective;
      }
      idempotencyKey ||= crypto.randomUUID();
      job.value = await auth.client.createReviewJob(
        selectedFile.value,
        false,
        settings.reviewPerspective,
        undefined,
        idempotencyKey,
      );
      setProgress("rules", 45, "后台任务已提交，等待执行");
      scheduleJobPolling(800);
      return job.value;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "任务提交失败";
      resetProgress();
      return null;
    } finally {
      busy.value = false;
    }
  }

  async function refreshJob(fromPoll = false): Promise<void> {
    if (!job.value || refreshInFlight) return;
    const jobId = job.value.job_id;
    const requestGeneration = generation;
    refreshInFlight = true;
    pollAbort = new AbortController();
    let nextPollDelay: number | null = null;
    try {
      const nextJob = await auth.client.getReviewJob(jobId, pollAbort.signal);
      if (generation !== requestGeneration || job.value?.job_id !== jobId) return;
      job.value = nextJob;
      pollFailures = 0;

      if (nextJob.status === "queued") {
        setProgress("upload", 20, nextJob.attempts > 0 ? "后台任务等待重试" : "后台任务排队中");
        nextPollDelay = 1_500;
      } else if (nextJob.status === "running") {
        setProgress("llm", 72, "后台任务正在审查中");
        nextPollDelay = 2_000;
      } else if (nextJob.status === "succeeded" && nextJob.report_id) {
        stopJobPolling();
        finishProgress("后台审查完成");
        await loadReport(nextJob.report_id);
        void reportsStore.refresh();
      } else if (nextJob.status === "failed" || nextJob.status === "dead_letter") {
        stopJobPolling();
        error.value =
          nextJob.error || (nextJob.status === "failed" ? "后台审查失败" : "后台任务多次重试后仍失败");
        resetProgress();
      }
    } catch (err) {
      if (generation !== requestGeneration) return;
      if (err instanceof DOMException && err.name === "AbortError") return;
      error.value = err instanceof Error ? `刷新后台任务失败：${err.message}` : "刷新后台任务失败";
      if (err instanceof ApiError && [401, 403, 404].includes(err.status)) {
        stopJobPolling();
        return;
      }
      if (fromPoll && job.value?.job_id === jobId) {
        pollFailures += 1;
        nextPollDelay = Math.min(10_000, 1_500 * 2 ** pollFailures);
      }
    } finally {
      if (generation === requestGeneration) {
        refreshInFlight = false;
        pollAbort = null;
        if (nextPollDelay !== null) scheduleJobPolling(nextPollDelay);
      }
    }
  }

  async function retryJob(): Promise<void> {
    if (!job.value || job.value.status !== "dead_letter" || busy.value) return;
    error.value = "";
    const jobId = job.value.job_id;
    stopJobPolling();
    const requestGeneration = generation;
    const controller = new AbortController();
    retryAbort = controller;
    busy.value = true;
    try {
      const retried = await auth.client.retryReviewJob(jobId, controller.signal);
      if (generation !== requestGeneration) return;
      job.value = retried;
      setProgress("upload", 18, "死信任务已重新入队");
      scheduleJobPolling(800);
    } catch (err) {
      if (generation === requestGeneration) {
        error.value = err instanceof Error ? err.message : "任务重新入队失败";
      }
    } finally {
      if (generation === requestGeneration) {
        retryAbort = null;
        busy.value = false;
      }
    }
  }

  async function setFindingStatus(findingId: string, status: ReviewStatus): Promise<boolean> {
    if (!report.value) return false;
    error.value = "";
    try {
      report.value = await auth.client.updateFindingStatus(
        report.value.report_id,
        findingId,
        status,
        report.value.revision,
      );
      void reportsStore.refresh();
      return true;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "更新审查状态失败";
      return false;
    }
  }

  async function modifyClause(findingId: string, clauseId: string, text: string): Promise<boolean> {
    if (!report.value) return false;
    error.value = "";
    try {
      report.value = await auth.client.updateClauseText(
        report.value.report_id,
        clauseId,
        text,
        findingId,
        report.value.revision,
      );
      selectFinding(findingId);
      void reportsStore.refresh();
      return true;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "修改合同内容失败";
      return false;
    }
  }

  async function addManualFinding(payload: ManualFindingPayload): Promise<boolean> {
    if (!report.value) return false;
    error.value = "";
    try {
      const beforeIds = new Set(report.value.findings.map((finding) => finding.id));
      report.value = await auth.client.addManualFinding(
        report.value.report_id,
        payload,
        report.value.revision,
      );
      const added = report.value.findings.find((finding) => !beforeIds.has(finding.id));
      selectFinding(
        added?.id ?? report.value.findings[report.value.findings.length - 1]?.id ?? null,
      );
      void reportsStore.refresh();
      return true;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "添加人工发现失败";
      return false;
    }
  }

  function resetWorkflow(): void {
    stopJobPolling();
    job.value = null;
    report.value = null;
    activeFindingId.value = null;
    selectedFile.value = null;
    error.value = "";
    riskFilter.value = "all";
    statusFilter.value = "all";
    keywordFilter.value = "";
    uploadSessionKey.value += 1;
    resetProgress();
  }

  function clearSession(): void {
    resetWorkflow();
    reportsStore.clear();
  }

  return {
    report,
    selectedFile,
    selectedFileName,
    job,
    busy,
    error,
    uploadSessionKey,
    riskFilter,
    statusFilter,
    keywordFilter,
    activeFindingId,
    focusToken,
    progress,
    clauseRisk,
    paneFindings,
    filteredFindings,
    selectFile,
    selectFinding,
    loadReport,
    runSyncReview,
    submitBackgroundJob,
    refreshJob,
    retryJob,
    stopJobPolling,
    setFindingStatus,
    modifyClause,
    addManualFinding,
    resetWorkflow,
    clearSession,
  };
});

import { ref, type ComputedRef, type Ref } from "vue";

import { ApiClient } from "./api";
import type { ReviewJob, ReviewPerspective } from "./types";

interface NavigationScope {
  current(): number;
}

export interface ReviewJobPollingOptions {
  reviewPerspective: Ref<ReviewPerspective>;
  selectedFile: Ref<File | null>;
  busy: Ref<boolean>;
  navigationScope: NavigationScope;
  beginOperation: () => number;
  showError: (scopeToken: number, message: string) => void;
  startProgress: () => void;
  setProgress: (step: "upload" | "rules" | "llm" | "report", percent: number, message: string) => void;
  finishProgress: (message: string) => void;
  resetProgress: () => void;
  loadCompletedReport: (reportId: string) => Promise<void>;
  refreshReports: (scopeToken?: number) => Promise<void>;
}

/** Owns asynchronous review-job submission, retries and polling lifecycle. */
export function useReviewJobPolling(
  client: ComputedRef<ApiClient>,
  options: ReviewJobPollingOptions,
) {
  const job = ref<ReviewJob | null>(null);
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let pollAbort: AbortController | null = null;
  let refreshInFlight = false;
  let pollFailures = 0;
  let idempotencyKey: string | null = null;

  function stopJobPolling() {
    if (pollTimer !== null) clearTimeout(pollTimer);
    pollTimer = null;
    pollAbort?.abort();
    pollAbort = null;
    refreshInFlight = false;
    pollFailures = 0;
  }

  function scheduleJobPolling(delayMs = 1_500) {
    if (!job.value || !["queued", "running"].includes(job.value.status)) return;
    if (pollTimer !== null) clearTimeout(pollTimer);
    pollTimer = setTimeout(() => {
      pollTimer = null;
      void refreshJob(true);
    }, delayMs);
  }

  async function submitJob() {
    if (!options.selectedFile.value) return;
    const scopeToken = options.beginOperation();
    stopJobPolling();
    options.busy.value = true;
    options.startProgress();
    try {
      localStorage.setItem("contract-agent-review-perspective", options.reviewPerspective.value);
      idempotencyKey ||= crypto.randomUUID();
      job.value = await client.value.createReviewJob(
        options.selectedFile.value,
        false,
        options.reviewPerspective.value,
        undefined,
        idempotencyKey,
      );
      options.setProgress("rules", 45, "后台任务已提交，等待执行");
      scheduleJobPolling(800);
    } catch (err) {
      options.showError(scopeToken, err instanceof Error ? err.message : "任务提交失败");
      options.resetProgress();
    } finally {
      options.busy.value = false;
    }
  }

  async function refreshJob(fromPoll = false) {
    if (!job.value || refreshInFlight) return;
    const scopeToken = options.navigationScope.current();
    const jobId = job.value.job_id;
    refreshInFlight = true;
    pollAbort = new AbortController();
    let nextPollDelay: number | null = null;
    try {
      const nextJob = await client.value.getReviewJob(jobId, pollAbort.signal);
      if (job.value?.job_id !== jobId) return;
      job.value = nextJob;
      pollFailures = 0;
      if (nextJob.status === "queued") {
        options.setProgress("upload", 18, nextJob.attempts > 0 ? "后台任务等待重试（自动刷新）" : "后台任务排队中（自动刷新）");
        nextPollDelay = 1_500;
      } else if (nextJob.status === "running") {
        options.setProgress("llm", 72, "后台任务审查中（自动刷新）");
        nextPollDelay = 2_000;
      } else if (nextJob.status === "succeeded" && nextJob.report_id) {
        stopJobPolling();
        options.finishProgress("后台审查完成");
        await options.loadCompletedReport(nextJob.report_id);
        await options.refreshReports(options.navigationScope.current());
      } else if (nextJob.status === "failed" || nextJob.status === "dead_letter") {
        stopJobPolling();
        options.showError(scopeToken, nextJob.error || (nextJob.status === "failed" ? "后台审查失败" : "后台任务多次重试后仍失败"));
        options.resetProgress();
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      options.showError(scopeToken, err instanceof Error ? `刷新后台任务失败：${err.message}` : "刷新后台任务失败");
      if (fromPoll && job.value?.job_id === jobId) {
        pollFailures += 1;
        nextPollDelay = Math.min(10_000, 1_500 * 2 ** pollFailures);
      }
    } finally {
      refreshInFlight = false;
      pollAbort = null;
      if (nextPollDelay !== null) scheduleJobPolling(nextPollDelay);
    }
  }

  async function retryJob() {
    if (!job.value || job.value.status !== "dead_letter") return;
    const scopeToken = options.beginOperation();
    options.busy.value = true;
    try {
      job.value = await client.value.retryReviewJob(job.value.job_id);
      options.setProgress("upload", 18, "死信任务已重新入队");
      scheduleJobPolling(800);
    } catch (err) {
      options.showError(scopeToken, err instanceof Error ? err.message : "任务重新入队失败");
    } finally {
      options.busy.value = false;
    }
  }

  function resetJob() {
    stopJobPolling();
    job.value = null;
    idempotencyKey = null;
  }

  return { job, submitJob, refreshJob, retryJob, stopJobPolling, resetJob };
}

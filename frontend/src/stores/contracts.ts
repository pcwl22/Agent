import { ref } from "vue";
import { defineStore } from "pinia";
import { ApiError } from "@/http/client";
import type { AgentTask, ContractItem, ReviewJob, ReviewPerspective } from "@/types";
import { useAuthStore } from "./auth";

export const useContractsStore = defineStore("contracts", () => {
  const auth = useAuthStore();

  const items = ref<ContractItem[]>([]);
  const hasMore = ref(false);
  const cursor = ref<string | null>(null);
  const loading = ref(false);
  const busy = ref(false);
  const error = ref("");

  const selectedFile = ref<File | null>(null);
  const uploadedContract = ref<ContractItem | null>(null);
  const perspective = ref<ReviewPerspective>("neutral");

  const activeJob = ref<ReviewJob | null>(null);
  const activeTask = ref<AgentTask | null>(null);

  const reviewKeys = new Map<string, string>();
  let listAbort: AbortController | null = null;
  let actionAbort: AbortController | null = null;
  let pollAbort: AbortController | null = null;
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let generation = 0;
  let refreshInFlight = false;
  let pollFailures = 0;

  function stopPolling(): void {
    generation += 1;
    if (pollTimer !== null) globalThis.clearTimeout(pollTimer);
    pollTimer = null;
    pollAbort?.abort();
    pollAbort = null;
    refreshInFlight = false;
    pollFailures = 0;
  }

  function schedulePoll(delayMs = 1_500): void {
    if (!activeJob.value || !["queued", "running"].includes(activeJob.value.status)) return;
    if (pollTimer !== null) globalThis.clearTimeout(pollTimer);
    pollTimer = globalThis.setTimeout(() => {
      pollTimer = null;
      void refreshTask(true);
    }, delayMs);
  }

  async function refreshContracts(append = false): Promise<void> {
    listAbort?.abort();
    const controller = new AbortController();
    listAbort = controller;
    loading.value = true;
    try {
      const page = await auth.client.listContracts(50, append ? cursor.value : null, controller.signal);
      if (controller.signal.aborted) return;
      const existing = new Set(append ? items.value.map((item) => item.contract_id) : []);
      items.value = [
        ...(append ? items.value : []),
        ...page.items.filter((item) => !existing.has(item.contract_id)),
      ];
      hasMore.value = page.has_more;
      cursor.value = page.next_cursor ?? null;
    } catch (err) {
      if (!controller.signal.aborted && !(err instanceof DOMException && err.name === "AbortError")) {
        error.value = err instanceof Error ? err.message : "加载合同列表失败";
      }
    } finally {
      if (listAbort === controller) loading.value = false;
    }
  }

  async function refreshTask(fromPoll = false): Promise<void> {
    if (!activeJob.value || refreshInFlight) return;
    const taskId = activeJob.value.job_id;
    const requestGeneration = generation;
    refreshInFlight = true;
    pollAbort = new AbortController();
    let nextDelay: number | null = null;

    try {
      const task = await auth.client.getTask(taskId, pollAbort.signal);
      if (generation !== requestGeneration || activeJob.value?.job_id !== taskId) return;
      activeTask.value = task;
      activeJob.value = {
        ...activeJob.value,
        status: task.status,
        report_id: task.report_id,
      };
      pollFailures = 0;
      if (task.status === "queued") nextDelay = 1_500;
      else if (task.status === "running") nextDelay = 2_000;
      else if (task.status === "succeeded") {
        stopPolling();
        await refreshContracts();
      } else if (task.status === "failed" || task.status === "dead_letter") {
        stopPolling();
        await refreshContracts();
      }
    } catch (err) {
      if (generation !== requestGeneration) return;
      if (err instanceof DOMException && err.name === "AbortError") return;
      error.value = err instanceof Error ? `查询任务进度失败：${err.message}` : "查询任务进度失败";
      if (err instanceof ApiError && [401, 403, 404].includes(err.status)) {
        stopPolling();
        return;
      }
      if (fromPoll && activeJob.value?.job_id === taskId) {
        pollFailures += 1;
        nextDelay = Math.min(10_000, 1_500 * 2 ** pollFailures);
      }
    } finally {
      if (generation === requestGeneration) {
        refreshInFlight = false;
        pollAbort = null;
        if (nextDelay !== null) schedulePoll(nextDelay);
      }
    }
  }

  function watchTask(taskId: string, filename = "合同审查"): void {
    stopPolling();
    activeTask.value = null;
    activeJob.value = {
      job_id: taskId,
      filename,
      status: "queued",
      review_perspective: perspective.value,
      attempts: 0,
      max_attempts: 3,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    };
    void refreshTask(true);
  }

  function clearTask(): void {
    stopPolling();
    activeJob.value = null;
    activeTask.value = null;
  }

  async function startContractReview(contract: ContractItem, signal: AbortSignal): Promise<string | null> {
    const intent = `${contract.contract_id}:${perspective.value}`;
    const key = reviewKeys.get(intent) ?? crypto.randomUUID();
    reviewKeys.set(intent, key);
    const result = await auth.client.reviewContract(contract.contract_id, perspective.value, signal, key);
    if (signal.aborted) return null;
    reviewKeys.delete(intent);
    return result.task_id;
  }

  async function uploadAndReview(): Promise<string | null> {
    const file = selectedFile.value;
    if (!file || busy.value) return null;
    actionAbort = new AbortController();
    const controller = actionAbort;
    error.value = "";
    busy.value = true;
    try {
      const contract = uploadedContract.value ?? (await auth.client.uploadContract(file, controller.signal));
      if (controller.signal.aborted) return null;
      uploadedContract.value = contract;
      await refreshContracts();
      if (controller.signal.aborted) return null;
      const taskId = await startContractReview(contract, controller.signal);
      if (!taskId) return null;
      selectedFile.value = null;
      uploadedContract.value = null;
      await refreshContracts();
      return taskId;
    } catch (err) {
      if (!controller.signal.aborted && !(err instanceof DOMException && err.name === "AbortError")) {
        error.value = err instanceof Error ? err.message : "上传并审查合同失败";
      }
      return null;
    } finally {
      if (actionAbort === controller) busy.value = false;
    }
  }

  async function reviewExisting(contract: ContractItem): Promise<string | null> {
    if (busy.value) return null;
    actionAbort = new AbortController();
    const controller = actionAbort;
    error.value = "";
    busy.value = true;
    try {
      const taskId = await startContractReview(contract, controller.signal);
      if (!taskId) return null;
      await refreshContracts();
      return taskId;
    } catch (err) {
      if (!controller.signal.aborted && !(err instanceof DOMException && err.name === "AbortError")) {
        error.value = err instanceof Error ? err.message : "发起审查任务失败";
      }
      return null;
    } finally {
      if (actionAbort === controller) busy.value = false;
    }
  }

  async function retryJob(): Promise<void> {
    if (!activeJob.value || activeJob.value.status !== "dead_letter" || busy.value) return;
    error.value = "";
    busy.value = true;
    try {
      const retried = await auth.client.retryReviewJob(activeJob.value.job_id);
      activeJob.value = retried;
      activeTask.value = null;
      schedulePoll(800);
    } catch (err) {
      error.value = err instanceof Error ? err.message : "重新入队失败";
    } finally {
      busy.value = false;
    }
  }

  async function fetchContractReportId(contractId: string): Promise<string | null> {
    error.value = "";
    busy.value = true;
    try {
      const rep = await auth.client.getContractReport(contractId);
      return rep.report_id;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "获取合同报告失败";
      return null;
    } finally {
      busy.value = false;
    }
  }

  function reset(): void {
    stopPolling();
    listAbort?.abort();
    actionAbort?.abort();
    items.value = [];
    hasMore.value = false;
    cursor.value = null;
    selectedFile.value = null;
    uploadedContract.value = null;
    activeJob.value = null;
    activeTask.value = null;
    reviewKeys.clear();
    error.value = "";
    busy.value = false;
    loading.value = false;
  }

  return {
    items,
    hasMore,
    loading,
    busy,
    error,
    selectedFile,
    uploadedContract,
    perspective,
    activeJob,
    activeTask,
    refreshContracts,
    refreshTask,
    watchTask,
    clearTask,
    stopPolling,
    uploadAndReview,
    reviewExisting,
    retryJob,
    fetchContractReportId,
    reset,
  };
});

import { computed, ref } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError, type ApiClient } from "./api";
import type { AgentTask } from "./types";
import { useReviewJobPolling } from "./useReviewJobPolling";

afterEach(() => vi.useRealTimers());

function task(status: AgentTask["status"], id = "task-1"): AgentTask {
  return { task_id: id, status, current_agent: null, agents: [], report_id: status === "succeeded" ? "report-1" : null };
}

function setup(getTask: ReturnType<typeof vi.fn>, retryReviewJob = vi.fn()) {
  const options = {
    taskMode: true, reviewPerspective: ref<"neutral">("neutral"), selectedFile: ref<File | null>(null), busy: ref(false),
    navigationScope: { current: () => 1 }, beginOperation: () => 1,
    showError: vi.fn(), startProgress: vi.fn(), setProgress: vi.fn(), finishProgress: vi.fn(), resetProgress: vi.fn(),
    loadCompletedReport: vi.fn().mockResolvedValue(undefined), refreshReports: vi.fn().mockResolvedValue(undefined),
  };
  const polling = useReviewJobPolling(computed(() => ({ getTask, retryReviewJob }) as unknown as ApiClient), options);
  return { polling, options };
}

it("polls all task states and stops once the saved report is available", async () => {
  vi.useFakeTimers();
  const getTask = vi.fn().mockResolvedValueOnce(task("queued")).mockResolvedValueOnce(task("running")).mockResolvedValue(task("succeeded"));
  const { polling, options } = setup(getTask);
  polling.watchTask("task-1");
  await vi.advanceTimersByTimeAsync(0);
  expect(polling.task.value?.status).toBe("queued");
  await vi.advanceTimersByTimeAsync(1_500);
  expect(polling.task.value?.status).toBe("running");
  await vi.advanceTimersByTimeAsync(2_000);
  expect(options.loadCompletedReport).toHaveBeenCalledWith("report-1");
  expect(options.refreshReports).toHaveBeenCalledOnce();
  await vi.advanceTimersByTimeAsync(20_000);
  expect(getTask).toHaveBeenCalledTimes(3);
});

it("aborts and discards late task responses after switching or leaving the page", async () => {
  vi.useFakeTimers();
  let resolveOld!: (value: AgentTask) => void;
  const getTask = vi.fn().mockImplementationOnce(() => new Promise<AgentTask>((resolve) => { resolveOld = resolve; }))
    .mockResolvedValue(task("running", "task-2"));
  const { polling, options } = setup(getTask);
  polling.watchTask("task-1");
  const oldSignal = getTask.mock.calls[0][1] as AbortSignal;
  polling.watchTask("task-2");
  resolveOld(task("succeeded"));
  await vi.advanceTimersByTimeAsync(0);
  expect(oldSignal.aborted).toBe(true);
  expect(polling.task.value?.task_id).toBe("task-2");
  expect(options.loadCompletedReport).not.toHaveBeenCalled();
  polling.resetJob();
  await vi.advanceTimersByTimeAsync(20_000);
  expect(polling.task.value).toBeNull();
  expect(getTask).toHaveBeenCalledTimes(2);
});

it.each([401, 403, 404])("stops polling on HTTP %s", async (status) => {
  vi.useFakeTimers();
  const getTask = vi.fn().mockRejectedValue(new ApiError("unavailable", status));
  const { polling, options } = setup(getTask);
  polling.watchTask("task-1");
  await vi.advanceTimersByTimeAsync(20_000);
  expect(getTask).toHaveBeenCalledOnce();
  expect(options.showError).toHaveBeenCalledOnce();
});

it("retries transient failures with backoff and reports a failed job", async () => {
  vi.useFakeTimers();
  const getTask = vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue(task("failed"));
  const { polling, options } = setup(getTask);
  polling.watchTask("task-1");
  await vi.advanceTimersByTimeAsync(2_999);
  expect(getTask).toHaveBeenCalledOnce();
  await vi.advanceTimersByTimeAsync(1);
  expect(polling.task.value?.status).toBe("failed");
  expect(options.resetProgress).toHaveBeenCalledOnce();
  await vi.advanceTimersByTimeAsync(20_000);
  expect(getTask).toHaveBeenCalledTimes(2);
});

it("does not restore a dead-letter retry response after a reset", async () => {
  vi.useFakeTimers();
  let resolveRetry!: (value: unknown) => void;
  const retry = vi.fn().mockImplementation(() => new Promise((resolve) => { resolveRetry = resolve; }));
  const { polling } = setup(vi.fn().mockResolvedValue(task("dead_letter")), retry);
  polling.watchTask("task-1");
  await vi.advanceTimersByTimeAsync(0);
  const pending = polling.retryJob();
  polling.resetJob();
  resolveRetry({ job_id: "task-1", status: "queued" });
  await pending;
  expect((retry.mock.calls[0][1] as AbortSignal).aborted).toBe(true);
  expect(polling.job.value).toBeNull();
});

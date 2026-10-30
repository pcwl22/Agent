import { computed, ref } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, type ApiClient } from "./api";
import type { ReviewJob } from "./types";
import { useReviewJobPolling } from "./useReviewJobPolling";

function queuedJob(): ReviewJob {
  return {
    job_id: "job-1",
    status: "queued",
    filename: "contract.txt",
    review_perspective: "neutral",
    attempts: 0,
    max_attempts: 3,
    created_at: "2026-08-17T00:00:00Z",
    updated_at: "2026-08-17T00:00:00Z",
  };
}

describe("useReviewJobPolling", () => {
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

  it("keeps the selected file and intent on rejection and retries only on user action", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("localStorage", { setItem: vi.fn() });
    const file = new File(["contract"], "saved.txt");
    const selectedFile = ref<File | null>(file);
    const perspective = ref<"neutral" | "party_a">("neutral");
    const createReviewJob = vi.fn().mockRejectedValue(new ApiError("队列已满，请稍后手动重试", 429, "job_queue_full", undefined, 5));
    const showError = vi.fn();
    const busy = ref(false);
    const polling = useReviewJobPolling(computed(() => ({ createReviewJob }) as unknown as ApiClient), {
      reviewPerspective: perspective, selectedFile, busy,
      navigationScope: { current: () => 1 }, beginOperation: () => 1,
      showError, startProgress: vi.fn(), setProgress: vi.fn(), finishProgress: vi.fn(), resetProgress: vi.fn(),
      loadCompletedReport: vi.fn(), refreshReports: vi.fn(),
    });
    await polling.submitJob();
    const originalKey = createReviewJob.mock.calls[0]?.[4];
    expect(selectedFile.value).toBe(file);
    expect(busy.value).toBe(false);
    expect(polling.job.value).toBeNull();
    expect(showError).toHaveBeenCalledWith(1, expect.stringContaining("手动重试"));
    await vi.advanceTimersByTimeAsync(60_000);
    expect(createReviewJob).toHaveBeenCalledTimes(1);
    await polling.submitJob();
    expect(createReviewJob.mock.calls[1]?.[4]).toBe(originalKey);
    perspective.value = "party_a";
    await polling.submitJob();
    expect(createReviewJob.mock.calls[2]?.[4]).not.toBe(originalKey);
    polling.resetJob();
  });

  it("cancels a scheduled refresh when the workflow resets", async () => {
    vi.useFakeTimers();
    const getReviewJob = vi.fn().mockResolvedValue(queuedJob());
    const client = computed(() => ({ getReviewJob }) as unknown as ApiClient);
    const polling = useReviewJobPolling(client, {
      reviewPerspective: ref("neutral"),
      selectedFile: ref(null),
      busy: ref(false),
      navigationScope: { current: () => 1 },
      beginOperation: () => 1,
      showError: vi.fn(),
      startProgress: vi.fn(),
      setProgress: vi.fn(),
      finishProgress: vi.fn(),
      resetProgress: vi.fn(),
      loadCompletedReport: vi.fn(),
      refreshReports: vi.fn(),
    });
    polling.job.value = queuedJob();

    await polling.refreshJob(true);
    expect(getReviewJob).toHaveBeenCalledTimes(1);

    polling.resetJob();
    await vi.advanceTimersByTimeAsync(2_000);

    expect(getReviewJob).toHaveBeenCalledTimes(1);
    expect(polling.job.value).toBeNull();
  });
});

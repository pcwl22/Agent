import { computed, ref } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ApiClient } from "./api";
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
  afterEach(() => vi.useRealTimers());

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

import { describe, expect, it, vi } from "vitest";

import { ApiError } from "./api";
import { createOrReuseCandidateIteration } from "./candidateIteration";
import type { IterationRun } from "./types";

function run(iterationId: string, candidateId: string): IterationRun {
  return {
    iteration_id: iterationId,
    candidate_id: candidateId,
    mode: "manual",
    status: "awaiting_approval",
    baseline_revision: 4,
    policy: {},
    result: {},
    created_at: "2026-07-10T00:00:00Z",
    updated_at: "2026-07-10T00:00:00Z",
  };
}

describe("candidate iteration entry", () => {
  it("reuses an existing candidate iteration without creating a duplicate", async () => {
    const existing = run("iter-existing", "cand-1");
    const client = {
      listIterations: vi.fn().mockResolvedValue([existing]),
      createIteration: vi.fn(),
    };

    await expect(createOrReuseCandidateIteration(client, "cand-1")).resolves.toEqual({
      run: existing,
      reused: true,
    });
    expect(client.createIteration).not.toHaveBeenCalled();
  });

  it("creates a governed manual iteration when none exists", async () => {
    const created = run("iter-new", "cand-1");
    const client = {
      listIterations: vi.fn().mockResolvedValue([]),
      createIteration: vi.fn().mockResolvedValue(created),
    };

    await expect(createOrReuseCandidateIteration(client, "cand-1")).resolves.toEqual({
      run: created,
      reused: false,
    });
    expect(client.createIteration).toHaveBeenCalledWith("cand-1", "manual");
  });

  it("recovers a concurrent 409 by querying and reusing the winner", async () => {
    const winner = run("iter-winner", "cand-1");
    const client = {
      listIterations: vi.fn()
        .mockResolvedValueOnce([])
        .mockResolvedValueOnce([winner]),
      createIteration: vi.fn().mockRejectedValue(new ApiError("conflict", 409)),
    };

    await expect(createOrReuseCandidateIteration(client, "cand-1")).resolves.toEqual({
      run: winner,
      reused: true,
    });
    expect(client.listIterations).toHaveBeenCalledTimes(2);
  });

  it("preserves an unrecoverable conflict or ordinary error", async () => {
    const conflict = new ApiError("candidate processed", 409);
    const client = {
      listIterations: vi.fn().mockResolvedValue([]),
      createIteration: vi.fn().mockRejectedValue(conflict),
    };

    await expect(createOrReuseCandidateIteration(client, "cand-1")).rejects.toBe(conflict);
  });
});

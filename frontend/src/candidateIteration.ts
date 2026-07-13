import { ApiError } from "./api";
import type { ApiClient } from "./api";
import type { IterationRun } from "./types";

type CandidateIterationClient = Pick<ApiClient, "createIteration" | "listIterations">;

export interface CandidateIterationResult {
  run: IterationRun;
  reused: boolean;
}

function findCandidateIteration(runs: IterationRun[], candidateId: string): IterationRun | undefined {
  return runs.find((run) => run.candidate_id === candidateId);
}

export async function createOrReuseCandidateIteration(
  client: CandidateIterationClient,
  candidateId: string,
): Promise<CandidateIterationResult> {
  const existing = findCandidateIteration(await client.listIterations(), candidateId);
  if (existing) return { run: existing, reused: true };

  try {
    return {
      run: await client.createIteration(candidateId, "manual"),
      reused: false,
    };
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 409) throw error;

    try {
      const concurrent = findCandidateIteration(await client.listIterations(), candidateId);
      if (concurrent) return { run: concurrent, reused: true };
    } catch {
      // Preserve the actionable create conflict when conflict recovery cannot query the winner.
    }
    throw error;
  }
}

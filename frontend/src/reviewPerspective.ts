import type { ReviewPerspective } from "./types";

const supportedPerspectives = new Set<ReviewPerspective>(["neutral", "party_a", "party_b"]);

export function normalizeReviewPerspective(value: string | null): ReviewPerspective {
  return supportedPerspectives.has(value as ReviewPerspective)
    ? value as ReviewPerspective
    : "neutral";
}

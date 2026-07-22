import { describe, expect, it } from "vitest";

import { normalizeReviewPerspective } from "./reviewPerspective";

describe("normalizeReviewPerspective", () => {
  it.each(["neutral", "party_a", "party_b"])("keeps supported value %s", (value) => {
    expect(normalizeReviewPerspective(value)).toBe(value);
  });

  it.each([null, "", "buyer", "PARTY_A"])("falls back for stale value %s", (value) => {
    expect(normalizeReviewPerspective(value)).toBe("neutral");
  });
});

import { describe, expect, it } from "vitest";
import {
  canVerifyRealSampleLabel,
  datasetExclusionLabel,
  datasetIdentityPresentation,
  realSampleProvenancePresentation,
  shortDatasetHash,
} from "./datasetPresentation";
import {
  canApproveIteration,
  canRollbackIteration,
  formatMetricDelta,
  iterationModeLabel,
  iterationResultPresentation,
  iterationStatusMeta,
} from "./iterationPresentation";
import { coverageLevel, coveragePriority, coverageRuleMatches } from "./coverageMatrix";
import type { RuleItem } from "@/types";

const VALID_HASH = "a".repeat(64);

describe("dataset, iteration & coverage presentations", () => {
  it("validates sample provenance & independent verifier rule", () => {
    const sample = {
      provenance_schema: "real-sample-provenance/v1",
      provenance_version: 1,
      example_fingerprints: [VALID_HASH],
      source_refs: ["ref-1"],
      split: "validation" as const,
      expected_rule_ids: ["R-1"],
      must_not_hit: [],
      label_provenance: {
        policy: "complete" as const,
        status: "provisional" as const,
        source: "manual" as const,
        derived_from_prediction: false,
        label_fingerprint: VALID_HASH,
        labeled_by: "maker-1",
      },
    };
    expect(canVerifyRealSampleLabel(sample, "maker-1", true)).toBe(false);
    expect(canVerifyRealSampleLabel(sample, "checker-1", true)).toBe(true);
    expect(realSampleProvenancePresentation(sample).verified).toBe(false);
    expect(
      realSampleProvenancePresentation({
        ...sample,
        label_provenance: { ...sample.label_provenance, status: "verified" },
      }).verified,
    ).toBe(true);
    expect(shortDatasetHash(VALID_HASH)).toBe("aaaaaaaaaaaa");
    expect(datasetExclusionLabel("candidate_fingerprint_overlap")).toBe("与候选训练证据内容重合");
    expect(datasetIdentityPresentation(null).verified).toBe(false);
  });

  it("formats iteration status, delta, and result completeness", () => {
    expect(iterationStatusMeta("awaiting_approval").label).toBe("等待审批");
    expect(iterationModeLabel("manual")).toBe("人工审批");
    expect(canApproveIteration("awaiting_approval")).toBe(true);
    expect(canRollbackIteration("promoted")).toBe(true);
    expect(formatMetricDelta(0.8, 0.9, { percent: true })).toBe("+10.00%");
    expect(iterationResultPresentation({ error_code: "iteration_evaluation_failed" }).errorMessage).toContain("隔离评估执行失败");
  });

  it("computes coverage matrix matching and levels", () => {
    const rule = {
      id: "R-PAY",
      display_id: "付款",
      name: "付款账期过长",
      reference: "",
      suggestion: "",
      any_of: ["120日内支付"],
      keywords: [],
    } as unknown as RuleItem;
    expect(coverageRuleMatches(rule, ["PAYMENT", "付款"])).toBe(true);
    expect(coverageLevel(0, 0, 0, { confirmed: 0, dismissed: 0, pending: 0 }).label).toBe("空白");
    expect(coveragePriority(1, 0, { confirmed: 0, dismissed: 0, pending: 0 }).label).toBe("P0");
  });
});

import { describe, expect, it } from "vitest";

import {
  canVerifyRealSampleLabel,
  datasetExclusionLabel,
  datasetIdentityPresentation,
  realSampleProvenancePresentation,
  shortDatasetHash,
} from "./datasetPresentation";

describe("dataset provenance presentation", () => {
  it("maps stable exclusion reason codes to operator-facing Chinese", () => {
    expect(datasetExclusionLabel("candidate_fingerprint_overlap")).toBe("与候选训练证据内容重合");
    expect(datasetExclusionLabel("candidate_source_ref_overlap")).toBe("与候选训练证据来源相同");
    expect(datasetExclusionLabel("invalid_provenance")).toBe("来源指纹校验失败");
    expect(datasetExclusionLabel("unverified_provenance")).toBe("缺少可验证来源");
    expect(datasetExclusionLabel("non_evaluation_split")).toBe("样本不属于验证或留出集");
    expect(datasetExclusionLabel("unverified_labels")).toBe("标签尚未验证");
    expect(datasetExclusionLabel("incomplete_labels")).toBe("标签不完整");
    expect(datasetExclusionLabel("prediction_derived_labels")).toBe("标签来源于模型预测");
    expect(datasetExclusionLabel("future_reason")).toBe("future_reason");
  });

  it("shortens dataset hashes without accepting malformed digests", () => {
    expect(shortDatasetHash("a".repeat(64))).toBe("aaaaaaaaaaaa");
    expect(shortDatasetHash("not-a-digest")).toBe("身份不可用");
    expect(shortDatasetHash(undefined)).toBe("身份不可用");
  });

  it("fails closed when a real sample has no verifiable provenance evidence", () => {
    expect(realSampleProvenancePresentation({
      provenance_schema: "real-sample-provenance/v1",
      provenance_version: 1,
      example_fingerprints: [],
      source_refs: [],
      split: "quarantine",
      label_provenance: {
        policy: "partial",
        status: "provisional",
        source: "legacy_unknown",
        derived_from_prediction: null,
        verified_by: null,
        verified_at: null,
      },
    })).toEqual({
      verified: false,
      label: "隔离样本，不参与迭代门禁",
      fingerprintCount: 0,
      sourceRefCount: 0,
      schemaLabel: "real-sample-provenance/v1 · v1",
      splitLabel: "隔离区",
    });
  });

  it("summarizes verified sample provenance without exposing source refs", () => {
    const presentation = realSampleProvenancePresentation({
      provenance_schema: "real-sample-provenance/v1",
      provenance_version: 2,
      example_fingerprints: ["b".repeat(64), "c".repeat(64)],
      source_refs: ["report:secret:finding:1"],
      split: "holdout",
      label_provenance: {
        policy: "complete",
        status: "verified",
        source: "manual",
        derived_from_prediction: false,
        verified_by: "curator-1",
        verified_at: "2026-07-10T00:00:00Z",
      },
    });

    expect(presentation).toEqual({
      verified: true,
      label: "标签与来源已验证，可纳入迭代门禁",
      fingerprintCount: 2,
      sourceRefCount: 1,
      schemaLabel: "real-sample-provenance/v1 · v2",
      splitLabel: "留出集",
    });
    expect(JSON.stringify(presentation)).not.toContain("report:secret");
  });

  it("excludes train, provisional, incomplete, and prediction-derived labels", () => {
    const base = {
      provenance_schema: "real-sample-provenance/v1",
      provenance_version: 1,
      example_fingerprints: ["a".repeat(64)],
      source_refs: [],
      split: "validation" as const,
      label_provenance: {
        policy: "complete" as const,
        status: "verified" as const,
        source: "manual" as const,
        derived_from_prediction: false,
        verified_by: "curator-1",
        verified_at: "2026-07-10T00:00:00Z",
      },
    };

    expect(realSampleProvenancePresentation({ ...base, split: "train" }).label)
      .toBe("训练样本，不参与本候选质量门禁");
    expect(realSampleProvenancePresentation({
      ...base,
      label_provenance: { ...base.label_provenance, status: "provisional", verified_by: null, verified_at: null },
    }).label).toBe("标签尚未验证，迭代门禁默认排除");
    expect(realSampleProvenancePresentation({
      ...base,
      label_provenance: { ...base.label_provenance, policy: "partial" },
    }).label).toBe("标签不完整，迭代门禁默认排除");
    expect(realSampleProvenancePresentation({
      ...base,
      label_provenance: { ...base.label_provenance, derived_from_prediction: true },
    }).label).toBe("标签来源于模型预测，迭代门禁默认排除");
  });

  it("fails closed when iteration dataset identity is absent", () => {
    expect(datasetIdentityPresentation(undefined)).toEqual({
      verified: false,
      hashLabel: "身份不可用",
      message: "缺少评估数据集身份，无法证明本次门禁可复现",
    });
  });

  it("presents a valid dataset identity by counts and digest only", () => {
    expect(datasetIdentityPresentation({
      schema: "iteration-evaluation-dataset/v1",
      counts: {
        builtin_included: 45,
        real_observed: 4,
        real_included: 1,
        real_excluded: 3,
        total_included: 46,
      },
      excluded_by_reason: { unverified_provenance: 3 },
      candidate_evidence_sha256: "a".repeat(64),
      real_sample_root_sha256: "b".repeat(64),
      included_fingerprint_sha256: "c".repeat(64),
      dataset_root_sha256: "d".repeat(64),
    })).toEqual({
      verified: true,
      hashLabel: "dddddddddddd",
      message: "46 个用例纳入门禁，3 个真实样本被排除",
    });
  });

  it("allows only a different capable actor to verify the current label snapshot", () => {
    const sample = {
      expected_rule_ids: ["R-1"],
      must_not_hit: [],
      label_provenance: {
        status: "provisional" as const,
        derived_from_prediction: false,
        label_fingerprint: "a".repeat(64),
        labeled_by: "maker-1",
      },
    };

    expect(canVerifyRealSampleLabel(sample, "curator-1", true)).toBe(true);
    expect(canVerifyRealSampleLabel(sample, "maker-1", true)).toBe(false);
    expect(canVerifyRealSampleLabel(sample, "curator-1", false)).toBe(false);
    expect(canVerifyRealSampleLabel({
      ...sample,
      label_provenance: { ...sample.label_provenance, label_fingerprint: "stale" },
    }, "curator-1", true)).toBe(false);
  });
});

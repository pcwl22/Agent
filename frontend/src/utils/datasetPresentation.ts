import type { IterationDatasetIdentity } from "@/types";

const SHA256_PATTERN = /^[0-9a-f]{64}$/i;

const EXCLUSION_LABELS: Record<string, string> = {
  candidate_fingerprint_overlap: "与候选训练证据内容重合",
  candidate_source_ref_overlap: "与候选训练证据来源相同",
  invalid_provenance: "来源指纹校验失败",
  unverified_provenance: "缺少可验证来源",
  non_evaluation_split: "样本不属于验证或留出集",
  unverified_labels: "标签尚未验证",
  incomplete_labels: "标签不完整",
  prediction_derived_labels: "标签来源于模型预测",
};

const SPLIT_LABELS: Record<string, string> = {
  quarantine: "隔离区",
  train: "训练集",
  validation: "验证集",
  holdout: "留出集",
};

export interface SampleProvenanceInput {
  provenance_schema?: string | null;
  provenance_version?: number | null;
  example_fingerprints?: string[] | null;
  source_refs?: string[] | null;
  split?: "quarantine" | "train" | "validation" | "holdout" | null;
  label_provenance?: {
    policy?: "unlabeled" | "partial" | "complete" | null;
    status?: "unlabeled" | "provisional" | "verified" | null;
    source?: "manual" | "feedback" | "legacy_unknown" | null;
    derived_from_prediction?: boolean | null;
    label_fingerprint?: string | null;
    labeled_by?: string | null;
    labeled_at?: string | null;
    verified_by?: string | null;
    verified_at?: string | null;
  } | null;
}

export interface SampleProvenancePresentation {
  verified: boolean;
  label: string;
  fingerprintCount: number;
  sourceRefCount: number;
  schemaLabel: string;
  splitLabel: string;
}

export interface DatasetIdentityPresentation {
  verified: boolean;
  hashLabel: string;
  message: string;
}

export interface RealSampleVerificationInput {
  expected_rule_ids?: string[] | null;
  must_not_hit?: string[] | null;
  label_provenance?: {
    status?: "unlabeled" | "provisional" | "verified" | null;
    derived_from_prediction?: boolean | null;
    label_fingerprint?: string | null;
    labeled_by?: string | null;
  } | null;
}

export function canVerifyRealSampleLabel(
  sample: RealSampleVerificationInput,
  actorId: string | null | undefined,
  hasCapability: boolean,
): boolean {
  const provenance = sample.label_provenance;
  return Boolean(
    hasCapability &&
      actorId &&
      provenance?.status === "provisional" &&
      provenance.derived_from_prediction === false &&
      SHA256_PATTERN.test(provenance.label_fingerprint ?? "") &&
      provenance.labeled_by &&
      provenance.labeled_by !== actorId &&
      ((sample.expected_rule_ids?.length ?? 0) > 0 || (sample.must_not_hit?.length ?? 0) > 0),
  );
}

export function datasetExclusionLabel(reasonCode: string): string {
  return EXCLUSION_LABELS[reasonCode] ?? reasonCode;
}

export function shortDatasetHash(value: string | null | undefined): string {
  const normalized = value?.trim() ?? "";
  return SHA256_PATTERN.test(normalized) ? normalized.slice(0, 12).toLowerCase() : "身份不可用";
}

export function realSampleProvenancePresentation(
  sample: SampleProvenanceInput,
): SampleProvenancePresentation {
  const fingerprints = (sample.example_fingerprints ?? []).filter((value) => SHA256_PATTERN.test(value));
  const sourceRefCount = (sample.source_refs ?? []).filter((value) => value.trim()).length;
  const schemaValid = sample.provenance_schema === "real-sample-provenance/v1";
  const version =
    Number.isInteger(sample.provenance_version) && Number(sample.provenance_version) > 0
      ? Number(sample.provenance_version)
      : 0;
  const split = sample.split ?? "quarantine";
  const labelProvenance = sample.label_provenance;
  const evaluationSplit = split === "validation" || split === "holdout";
  const labelsVerified = labelProvenance?.status === "verified";
  const labelsComplete = labelProvenance?.policy === "complete";
  const humanLabels = labelProvenance?.derived_from_prediction === false;
  const sourceVerified = schemaValid && version > 0 && (fingerprints.length > 0 || sourceRefCount > 0);
  const verified = evaluationSplit && labelsVerified && labelsComplete && humanLabels && sourceVerified;
  let label = "标签与来源已验证，可纳入迭代门禁";
  if (split === "train") label = "训练样本，不参与本候选质量门禁";
  else if (!evaluationSplit) label = "隔离样本，不参与迭代门禁";
  else if (!labelsVerified) label = "标签尚未验证，迭代门禁默认排除";
  else if (!labelsComplete) label = "标签不完整，迭代门禁默认排除";
  else if (!humanLabels) label = "标签来源于模型预测，迭代门禁默认排除";
  else if (!sourceVerified) label = "来源未验证，迭代门禁默认排除";
  return {
    verified,
    label,
    fingerprintCount: fingerprints.length,
    sourceRefCount,
    schemaLabel: `${sample.provenance_schema || "provenance missing"} · v${version || "?"}`,
    splitLabel: SPLIT_LABELS[split] ?? split,
  };
}

export function datasetIdentityPresentation(
  identity: IterationDatasetIdentity | null | undefined,
): DatasetIdentityPresentation {
  if (!identity || shortDatasetHash(identity.dataset_root_sha256) === "身份不可用") {
    return {
      verified: false,
      hashLabel: "身份不可用",
      message: "缺少评估数据集身份，无法证明本次门禁可复现",
    };
  }
  return {
    verified: true,
    hashLabel: shortDatasetHash(identity.dataset_root_sha256),
    message: `${identity.counts.total_included} 个用例纳入门禁，${identity.counts.real_excluded} 个真实样本被排除`,
  };
}

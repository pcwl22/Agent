/*
 * frontend/src/types.ts
 * Module purpose: TypeScript source for the contract review frontend. Keep exports typed and side effects explicit.
 */

export type RiskLevel = "high" | "medium" | "low" | "info";
export type ReviewStatus = "pending" | "confirmed" | "dismissed" | "resolved";
export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "dead_letter";
export type ReviewPerspective = "neutral" | "party_a" | "party_b";
export type SidebarMenuKey =
  | "workbench"
  | "reports"
  | "contracts"
  | "rules-library"
  | "rules-test"
  | "rules-candidates"
  | "rules-real-samples"
  | "rules-feedback"
  | "rules-coverage"
  | "rules-evaluation"
  | "iterations"
  | "settings";

export interface HealthResponse {
  status: string;
  llm_enabled: boolean;
  auth_enabled: boolean;
  persistent_store: string;
  iteration_auto_promote_enabled: boolean;
  max_upload_mb: number;
  rule_count: number;
  rules_ready: boolean;
}

export interface FrontendCapabilities {
  contract_review: boolean;
  evaluation_read: boolean;
  evaluation_write: boolean;
  evaluation_verify: boolean;
  rules_read: boolean;
  rules_test: boolean;
  rules_break_glass: boolean;
  rules_version_write: boolean;
  iteration_evaluate: boolean;
  iteration_read: boolean;
  iteration_deploy: boolean;
  iteration_approve: boolean;
  iteration_rollback: boolean;
  iteration_delete?: boolean;
  audit_read: boolean;
}

export interface AuthMeResponse {
  schema_version: number;
  actor_id: string;
  tenant_id: string;
  credential_id: string;
  auth_method: string;
  local_development: boolean;
  roles: string[];
  scopes: string[];
  capabilities: FrontendCapabilities;
}

export type IterationMode = "shadow" | "manual" | "auto";
export type IterationStatus =
  | "pending"
  | "evaluating"
  | "evaluated"
  | "awaiting_approval"
  | "blocked"
  | "promoted"
  | "rolled_back"
  | "failed";

export interface IterationMetrics {
  cases: number;
  passed: number;
  failed: number;
  average_recall: number;
  missed: number;
  violations: number;
  unexpected: number;
}

export interface IterationQualityGate {
  name: string;
  observed: number;
  threshold: number;
  passed: boolean;
}

export interface IterationQualityResult {
  passed: boolean;
  policy?: Record<string, number>;
  gates?: IterationQualityGate[];
}

export interface IterationDatasetCounts {
  builtin_included: number;
  real_observed: number;
  real_included: number;
  real_excluded: number;
  total_included: number;
}

export interface IterationDatasetIdentity {
  schema: string;
  counts: IterationDatasetCounts;
  excluded_by_reason: Record<string, number>;
  candidate_evidence_sha256: string;
  real_sample_root_sha256: string;
  included_fingerprint_sha256: string;
  dataset_root_sha256: string;
}

export interface IterationEvent {
  id: number;
  event_type: string;
  detail: Record<string, unknown>;
  created_at: string;
}

export interface IterationRun {
  iteration_id: string;
  candidate_id: string;
  mode: IterationMode;
  status: IterationStatus;
  baseline_revision: number;
  baseline_version_id?: string | null;
  target_version_id?: string | null;
  approved_by?: string | null;
  rollback_actor?: string | null;
  rollback_reason?: string | null;
  policy: Record<string, number>;
  result?: {
    baseline?: IterationMetrics;
    candidate?: IterationMetrics;
    quality_gate?: IterationQualityResult;
    artifact_sha256?: string;
    evaluation_dataset_sha256?: string;
    dataset_identity?: IterationDatasetIdentity;
    updated_rule?: Record<string, unknown>;
    error_code?: string;
  };
  events?: IterationEvent[];
  created_at: string;
  updated_at: string;
}

export interface ReportListItem {
  report_id: string;
  contract_name: string;
  contract_type: string;
  created_at: string;
  total_findings: number;
  high: number;
  medium: number;
  low: number;
  info: number;
}

export interface ContractTypeOption {
  label: string;
  value: string;
}

export interface Clause {
  id: string;
  index: number;
  heading?: string | null;
  text: string;
  char_start: number;
  char_end: number;
}

export interface Finding {
  id: string;
  finding_type: string;
  risk_level: RiskLevel;
  title: string;
  detail: string;
  suggestion: string;
  clause_id?: string | null;
  evidence: {
    source_type: string;
    rule_id?: string | null;
    reference?: string | null;
    quote?: string | null;
  };
  metadata?: Record<string, unknown>;
  review_status: ReviewStatus;
  legal_basis?: Array<{ source: string; section: string; excerpt: string }>;
}

export interface ManualFindingPayload {
  title: string;
  detail: string;
  suggestion: string;
  risk_level: RiskLevel;
  finding_type: string;
  clause_id?: string | null;
  quote?: string | null;
  review_status?: ReviewStatus;
}

export interface ReportModificationHistoryItem {
  clause_id: string;
  old_text: string;
  new_text: string;
  revision: number;
  updated_at: string;
}

export interface ReviewReport {
  report_id: string;
  risk_score?: number | null;
  schema_version: string;
  revision: number;
  contract_name: string;
  contract_type: string;
  review_perspective: ReviewPerspective;
  created_at: string;
  source_sha256: string;
  current_text_sha256: string;
  updated_at: string;
  modification_history: ReportModificationHistoryItem[];
  parser_version: string;
  rule_version: string;
  rule_revision: number | null;
  rule_artifact_sha256: string;
  rule_artifact_status: string;
  rule_artifact_key_id: string;
  llm_provider: string;
  llm_model: string;
  prompt_version: string;
  llm_stats: Record<string, unknown>;
  pipeline_status: "complete" | "degraded" | "failed" | "legacy_unknown";
  degraded_steps: string[];
  error_codes: string[];
  rule_engine_executed: boolean;
  full_text: string;
  clauses: Clause[];
  findings: Finding[];
  summary: {
    high: number;
    medium: number;
    low: number;
    info: number;
    total: number;
  };
  trace: Array<{
    step: string;
    detail: string;
    status: string;
    error_code?: string | null;
    duration_ms?: number | null;
    timestamp: string;
  }>;
}

export interface ReviewJob {
  job_id: string;
  status: JobStatus;
  filename: string;
  review_perspective: ReviewPerspective;
  report_id?: string | null;
  error?: string | null;
  attempts: number;
  max_attempts: number;
  next_run_at?: string | null;
  last_error_code?: string | null;
  last_error_at?: string | null;
  dead_lettered_at?: string | null;
  lease_owner?: string | null;
  lease_expires_at?: string | null;
  heartbeat_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ContractItem {
  contract_id: string;
  filename: string;
  contract_type: string;
  status: "uploaded" | "reviewing" | "completed" | "failed";
  created_at: string;
  latest_task_id?: string | null;
  task_status?: JobStatus | null;
  report_id?: string | null;
}

export interface AgentTask {
  task_id: string;
  status: JobStatus;
  current_agent: string | null;
  report_id: string | null;
  agents: Array<{
    name: string;
    status: "waiting" | "running" | "completed" | "failed";
    duration_ms: number | null;
  }>;
}

export interface RuleItem {
  // Stable backend identifier used by APIs, evaluation fixtures, audit logs,
  // and persisted samples.
  id: string;
  // Localized UI identifier from /rules. Chinese rules use Chinese labels;
  // English rules use English identifiers without the internal R- prefix.
  display_id: string;
  language: "zh" | "en";
  name: string;
  type: string;
  finding_type: string;
  risk_level: string;
  enabled: boolean;
  reference: string;
  suggestion: string;
  keywords: string[];
  any_of: string[];
  none_of: string[];
  capture_hint: string;
  value_kind: string;
  unit_label: string;
  threshold?: number | null;
  compare: string;
  contract_types: string[];
  exclude_contract_types: string[];
  applicable_contract_types: string[];
}

export interface RuleVersion {
  version_id: string;
  created_at: string;
  message: string;
  rule_count: number;
  rules_path?: string;
}

export interface CursorPage<T> {
  items: T[];
  next_cursor?: string | null;
  has_more: boolean;
}

export interface RuleVersionDiffRule {
  rule_id: string;
  name: string;
  type: string;
  risk_level: string;
}

export interface RuleVersionDiffModified {
  rule_id: string;
  name: string;
  fields: string[];
}

export interface RuleVersionDiff {
  base_version_id?: string | null;
  target_version_id?: string | null;
  added: RuleVersionDiffRule[];
  removed: RuleVersionDiffRule[];
  modified: RuleVersionDiffModified[];
  summary: {
    added: number;
    removed: number;
    modified: number;
  };
}

export interface EvaluationCaseResult {
  file: string;
  recall: number;
  passed: boolean;
  matched: string[];
  missed: string[];
  violations: string[];
  unexpected: string[];
}

export interface EvaluationTrendItem {
  created_at: string;
  cases: number;
  passed: number;
  failed: number;
  average_recall: number;
  missed: number;
  violations: number;
  unexpected: number;
}

export interface EvaluationSummary {
  cases: number;
  passed: number;
  failed: number;
  average_recall: number;
  missed: number;
  violations: number;
  unexpected: number;
  results: EvaluationCaseResult[];
  trend: EvaluationTrendItem[];
}

export interface RealSample {
  sample_id: string;
  name: string;
  source_label: string;
  review_perspective: ReviewPerspective;
  redacted_text: string;
  expected_rule_ids: string[];
  must_not_hit: string[];
  example_fingerprints: string[];
  source_refs: string[];
  provenance_schema: "real-sample-provenance/v1";
  provenance_version: number;
  split: "quarantine" | "train" | "validation" | "holdout";
  label_provenance: {
    policy: "unlabeled" | "partial" | "complete";
    status: "unlabeled" | "provisional" | "verified";
    source: "manual" | "feedback" | "legacy_unknown";
    derived_from_prediction: boolean | null;
    label_fingerprint: string;
    labeled_by: string | null;
    labeled_at: string | null;
    verified_by: string | null;
    verified_at: string | null;
  };
  created_at: string;
}

export interface FeedbackSummary {
  reports: number;
  findings: number;
  pending: number;
  confirmed: number;
  dismissed: number;
  resolved: number;
  span_findings: number;
  span_confirmed: number;
  span_dismissed: number;
  span_average_confidence: number;
  rule_total: number;
  rule_pending: number;
  rule_confirmed: number;
  rule_dismissed: number;
}

export interface RuleImprovementItem {
  rule_id: string;
  title: string;
  total: number;
  confirmed: number;
  dismissed: number;
  pending: number;
  confirmed_rate: number;
  dismissed_rate: number;
  priority: "high" | "medium" | "low";
  action: "narrow" | "promote" | "review" | "observe";
  recommendation: string;
}

export interface RuleCandidateItem {
  candidate_id: string;
  rule_id: string;
  title: string;
  action: RuleImprovementItem["action"];
  priority: RuleImprovementItem["priority"];
  recommendation: string;
  examples: string[];
  example_fingerprints: string[];
  source_refs: string[];
  status: "open" | "accepted" | "rejected";
  source: "manual" | "autonomous";
  fingerprint?: string | null;
  created_by?: string | null;
  created_at: string;
}

export interface RuleCandidateDecisionResult {
  candidate: RuleCandidateItem;
  updated_rule?: RuleItem | null;
  version?: RuleVersion | null;
  message: string;
}

export interface SecurityPolicy {
  auth_enabled: boolean;
  tenant_isolation: string;
  data_redaction: string;
  retention_policy: string;
  audit_logging: string;
  external_llm_processing: string;
}

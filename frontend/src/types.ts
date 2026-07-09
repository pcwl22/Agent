/*
 * frontend/src/types.ts
 * Module purpose: TypeScript source for the contract review frontend. Keep exports typed and side effects explicit.
 */

export type RiskLevel = "high" | "medium" | "low" | "info";
export type ReviewStatus = "pending" | "confirmed" | "dismissed" | "resolved";
export type JobStatus = "queued" | "running" | "succeeded" | "failed";
export type ReviewPerspective = "neutral" | "party_a" | "party_b";
export type SidebarMenuKey =
  | "workbench"
  | "reports"
  | "rules-library"
  | "rules-test"
  | "rules-candidates"
  | "rules-real-samples"
  | "rules-feedback"
  | "rules-coverage"
  | "rules-span"
  | "rules-evaluation"
  | "settings";
export type ReviewModelMode = "standard" | "span";

export interface HealthResponse {
  status: string;
  llm_enabled: boolean;
  span_extraction_available: boolean;
  span_extraction_default_enabled: boolean;
  span_extraction_provider: string;
  span_extraction_local_model: string;
  span_extraction_status: string;
  span_extraction_error: string;
  auth_enabled: boolean;
  persistent_store: string;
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

export interface ReviewReport {
  report_id: string;
  contract_name: string;
  contract_type: string;
  review_perspective: ReviewPerspective;
  created_at: string;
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
  created_at: string;
  updated_at: string;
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
  cuad_available: boolean;
  cuad_documents: number;
  cuad_qas: number;
  cuad_answers: number;
  trend: EvaluationTrendItem[];
}

export interface RealSample {
  sample_id: string;
  name: string;
  source_label: string;
  redacted_text: string;
  expected_rule_ids: string[];
  must_not_hit: string[];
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
  rule_confirmed: number;
  rule_dismissed: number;
}

export interface RuleImprovementItem {
  rule_id: string;
  title: string;
  total: number;
  confirmed: number;
  dismissed: number;
  resolved: number;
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
  status: "open" | "accepted" | "rejected";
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
}

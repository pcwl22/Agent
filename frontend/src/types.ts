/*
 * frontend/src/types.ts
 * Module purpose: TypeScript source for the contract review frontend. Keep exports typed and side effects explicit.
 */

export type RiskLevel = "high" | "medium" | "low" | "info";
export type ReviewStatus = "pending" | "confirmed" | "dismissed" | "resolved";
export type JobStatus = "queued" | "running" | "succeeded" | "failed";
export type SidebarMenuKey = "workbench" | "reports" | "rules" | "settings";
export type ReviewModelMode = "standard" | "span";

export interface HealthResponse {
  status: string;
  llm_enabled: boolean;
  span_extraction_available: boolean;
  span_extraction_default_enabled: boolean;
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
  review_status: ReviewStatus;
}

export interface ReviewReport {
  report_id: string;
  contract_name: string;
  contract_type: string;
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
  report_id?: string | null;
  error?: string | null;
  created_at: string;
  updated_at: string;
}

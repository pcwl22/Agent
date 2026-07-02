/*
 * frontend/src/api.ts
 * Module purpose: TypeScript source for the contract review frontend. Keep exports typed and side effects explicit.
 */

import { authHeaders } from "./utils";
import type {
  EvaluationSummary,
  FeedbackSummary,
  Finding,
  HealthResponse,
  RealSample,
  ReportListItem,
  ReviewJob,
  ReviewReport,
  ReviewStatus,
  RuleVersion,
  SecurityPolicy,
  RuleItem,
  RuleImprovementItem,
} from "./types";

export class ApiClient {
  constructor(
    public baseUrl: string,
    public apiKey = "",
  ) {}

  private url(path: string): string {
    return `${this.baseUrl.replace(/\/$/, "")}${path}`;
  }

  private headers(extra?: HeadersInit): HeadersInit {
    return { ...authHeaders(this.apiKey), ...(extra ?? {}) };
  }

  async health(): Promise<HealthResponse> {
    const resp = await fetch(this.url("/health"));
    if (!resp.ok) throw new Error(`health failed: ${resp.status}`);
    return resp.json();
  }

  async listReports(): Promise<ReportListItem[]> {
    const resp = await fetch(this.url("/reports"), { headers: this.headers() });
    if (!resp.ok) return [];
    return resp.json();
  }

  async getReport(reportId: string): Promise<ReviewReport> {
    const resp = await fetch(this.url(`/report/${reportId}`), { headers: this.headers() });
    if (!resp.ok) throw new Error(`get report failed: ${resp.status}`);
    return resp.json();
  }

  async deleteReport(reportId: string): Promise<void> {
    const resp = await fetch(this.url(`/report/${reportId}`), {
      method: "DELETE",
      headers: this.headers(),
    });
    if (!resp.ok) throw new Error(await resp.text());
  }

  async review(file: File, spanExtraction = false): Promise<ReviewReport> {
    const form = new FormData();
    form.append("file", file);
    form.append("span_extraction", String(spanExtraction));
    const resp = await fetch(this.url("/review"), {
      method: "POST",
      headers: this.headers(),
      body: form,
    });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  }

  async createReviewJob(file: File, spanExtraction = false): Promise<ReviewJob> {
    const form = new FormData();
    form.append("file", file);
    form.append("span_extraction", String(spanExtraction));
    const resp = await fetch(this.url("/review-jobs"), {
      method: "POST",
      headers: this.headers(),
      body: form,
    });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  }

  async getReviewJob(jobId: string): Promise<ReviewJob> {
    const resp = await fetch(this.url(`/review-jobs/${jobId}`), { headers: this.headers() });
    if (!resp.ok) throw new Error(`get job failed: ${resp.status}`);
    return resp.json();
  }

  async updateFindingStatus(
    reportId: string,
    findingId: string,
    status: ReviewStatus,
  ): Promise<ReviewReport> {
    const resp = await fetch(this.url(`/report/${reportId}/finding/${findingId}`), {
      method: "PATCH",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify({ status }),
    });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  }

  async updateClauseText(
    reportId: string,
    clauseId: string,
    text: string,
    findingId?: string,
  ): Promise<ReviewReport> {
    const resp = await fetch(this.url(`/report/${reportId}/clause/${clauseId}`), {
      method: "PATCH",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify({ text, finding_id: findingId }),
    });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  }

  async downloadPdf(reportId: string): Promise<Blob> {
    const resp = await fetch(this.url(`/report/${reportId}/pdf`), { headers: this.headers() });
    if (!resp.ok) throw new Error(`download failed: ${resp.status}`);
    return resp.blob();
  }

  async listRules(): Promise<RuleItem[]> {
    const resp = await fetch(this.url("/rules"), { headers: this.headers() });
    if (!resp.ok) return [];
    return resp.json();
  }

  async updateRule(ruleId: string, patch: Partial<RuleItem>): Promise<RuleItem> {
    const resp = await fetch(this.url(`/rules/${ruleId}`), {
      method: "PATCH",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify(patch),
    });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  }

  async saveRuleVersion(message: string): Promise<RuleVersion> {
    const resp = await fetch(this.url("/rules/versions"), {
      method: "POST",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify({ message }),
    });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  }

  async listRuleVersions(): Promise<RuleVersion[]> {
    const resp = await fetch(this.url("/rules/versions"), { headers: this.headers() });
    if (!resp.ok) return [];
    return resp.json();
  }

  async rollbackRuleVersion(versionId: string): Promise<void> {
    const resp = await fetch(this.url(`/rules/versions/${versionId}/rollback`), {
      method: "POST",
      headers: this.headers(),
    });
    if (!resp.ok) throw new Error(await resp.text());
  }

  async testRules(text: string): Promise<Finding[]> {
    const resp = await fetch(this.url("/rules/test"), {
      method: "POST",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify({ text }),
    });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  }

  async evaluationSummary(): Promise<EvaluationSummary> {
    const resp = await fetch(this.url("/evaluation/summary"), { headers: this.headers() });
    if (!resp.ok) throw new Error(`evaluation failed: ${resp.status}`);
    return resp.json();
  }

  async createRealSample(payload: {
    name: string;
    text: string;
    expected_rule_ids: string[];
    must_not_hit: string[];
    source_label: string;
  }): Promise<RealSample> {
    const resp = await fetch(this.url("/evaluation/real-samples"), {
      method: "POST",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload),
    });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  }

  async listRealSamples(): Promise<RealSample[]> {
    const resp = await fetch(this.url("/evaluation/real-samples"), { headers: this.headers() });
    if (!resp.ok) return [];
    return resp.json();
  }

  async realSamplesSummary(): Promise<EvaluationSummary> {
    const resp = await fetch(this.url("/evaluation/real-samples/summary"), { headers: this.headers() });
    if (!resp.ok) throw new Error(`real sample evaluation failed: ${resp.status}`);
    return resp.json();
  }

  async feedbackSummary(): Promise<FeedbackSummary> {
    const resp = await fetch(this.url("/feedback/summary"), { headers: this.headers() });
    if (!resp.ok) throw new Error(`feedback summary failed: ${resp.status}`);
    return resp.json();
  }

  async ruleImprovements(): Promise<RuleImprovementItem[]> {
    const resp = await fetch(this.url("/feedback/rule-improvements"), { headers: this.headers() });
    if (!resp.ok) return [];
    return resp.json();
  }

  async securityPolicy(): Promise<SecurityPolicy> {
    const resp = await fetch(this.url("/security/policy"), { headers: this.headers() });
    if (!resp.ok) throw new Error(`security policy failed: ${resp.status}`);
    return resp.json();
  }
}

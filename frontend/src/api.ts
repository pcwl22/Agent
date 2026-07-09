/*
 * frontend/src/api.ts
 * Module purpose: TypeScript source for the contract review frontend. Keep exports typed and side effects explicit.
 */

import { authHeaders } from "./utils";
import type {
  ContractTypeOption,
  EvaluationSummary,
  FeedbackSummary,
  Finding,
  HealthResponse,
  ManualFindingPayload,
  RealSample,
  ReportListItem,
  ReviewJob,
  ReviewPerspective,
  ReviewReport,
  ReviewStatus,
  RuleVersion,
  SecurityPolicy,
  RuleItem,
  RuleCandidateDecisionResult,
  RuleCandidateItem,
  RuleImprovementItem,
  RuleVersionDiff,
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

  private async errorMessage(resp: Response): Promise<string> {
    const text = await resp.text();
    if (!text) return `request failed: ${resp.status}`;
    try {
      const body = JSON.parse(text) as { detail?: unknown };
      if (typeof body.detail === "string") return body.detail;
    } catch {
      // Keep the raw response when the server did not return JSON.
    }
    return text;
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
    if (!resp.ok) throw new Error(await this.errorMessage(resp));
  }

  async review(
    file: File,
    spanExtraction = false,
    reviewPerspective: ReviewPerspective = "neutral",
  ): Promise<ReviewReport> {
    const form = new FormData();
    form.append("file", file);
    form.append("span_extraction", String(spanExtraction));
    form.append("review_perspective", reviewPerspective);
    const resp = await fetch(this.url("/review"), {
      method: "POST",
      headers: this.headers(),
      body: form,
    });
    if (!resp.ok) throw new Error(await this.errorMessage(resp));
    return resp.json();
  }

  async createReviewJob(
    file: File,
    spanExtraction = false,
    reviewPerspective: ReviewPerspective = "neutral",
  ): Promise<ReviewJob> {
    const form = new FormData();
    form.append("file", file);
    form.append("span_extraction", String(spanExtraction));
    form.append("review_perspective", reviewPerspective);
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

  async addManualFinding(reportId: string, payload: ManualFindingPayload): Promise<ReviewReport> {
    const resp = await fetch(this.url(`/report/${reportId}/findings`), {
      method: "POST",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload),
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

  async listContractTypes(): Promise<ContractTypeOption[]> {
    const resp = await fetch(this.url("/contract-types"), { headers: this.headers() });
    if (!resp.ok) return [{ label: "全部合同", value: "all" }];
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

  async deleteRule(ruleId: string): Promise<void> {
    const resp = await fetch(this.url(`/rules/${ruleId}`), {
      method: "DELETE",
      headers: this.headers(),
    });
    if (!resp.ok) throw new Error(await this.errorMessage(resp));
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

  async latestRuleVersionDiff(): Promise<RuleVersionDiff> {
    const resp = await fetch(this.url("/rules/versions/latest-diff"), { headers: this.headers() });
    if (!resp.ok) {
      return {
        added: [],
        removed: [],
        modified: [],
        summary: { added: 0, removed: 0, modified: 0 },
      };
    }
    return resp.json();
  }

  async rollbackRuleVersion(versionId: string): Promise<void> {
    const resp = await fetch(this.url(`/rules/versions/${versionId}/rollback`), {
      method: "POST",
      headers: this.headers(),
    });
    if (!resp.ok) throw new Error(await resp.text());
  }

  async deleteRuleVersion(versionId: string): Promise<void> {
    const resp = await fetch(this.url(`/rules/versions/${versionId}`), {
      method: "DELETE",
      headers: this.headers(),
    });
    if (!resp.ok) throw new Error(await this.errorMessage(resp));
  }

  async testRules(text: string, contractType?: string): Promise<Finding[]> {
    const resp = await fetch(this.url("/rules/test"), {
      method: "POST",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify({ text, contract_type: contractType || "auto" }),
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

  async updateRealSample(sampleId: string, payload: {
    name: string;
    text: string;
    expected_rule_ids: string[];
    must_not_hit: string[];
    source_label: string;
  }): Promise<RealSample> {
    const resp = await fetch(this.url(`/evaluation/real-samples/${sampleId}`), {
      method: "PATCH",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload),
    });
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  }

  async deleteRealSample(sampleId: string): Promise<void> {
    const resp = await fetch(this.url(`/evaluation/real-samples/${sampleId}`), {
      method: "DELETE",
      headers: this.headers(),
    });
    if (!resp.ok) throw new Error(await resp.text());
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

  async convertRuleFeedbackToRealSample(ruleId: string): Promise<RealSample> {
    const resp = await fetch(this.url(`/feedback/rule-improvements/${ruleId}/real-sample`), {
      method: "POST",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify({}),
    });
    if (!resp.ok) throw new Error(await this.errorMessage(resp));
    return resp.json();
  }

  async convertRuleFeedbackToCandidate(ruleId: string): Promise<RuleCandidateItem> {
    const resp = await fetch(this.url(`/feedback/rule-improvements/${ruleId}/rule-candidate`), {
      method: "POST",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify({}),
    });
    if (!resp.ok) throw new Error(await this.errorMessage(resp));
    return resp.json();
  }

  async listRuleCandidates(status: RuleCandidateItem["status"] | "all" = "open"): Promise<RuleCandidateItem[]> {
    const resp = await fetch(this.url(`/feedback/rule-candidates?status=${encodeURIComponent(status)}`), { headers: this.headers() });
    if (!resp.ok) return [];
    return resp.json();
  }

  async acceptRuleCandidate(candidateId: string): Promise<RuleCandidateDecisionResult> {
    const resp = await fetch(this.url(`/feedback/rule-candidates/${candidateId}/accept`), {
      method: "POST",
      headers: this.headers(),
    });
    if (!resp.ok) throw new Error(await this.errorMessage(resp));
    return resp.json();
  }

  async rejectRuleCandidate(candidateId: string): Promise<RuleCandidateDecisionResult> {
    const resp = await fetch(this.url(`/feedback/rule-candidates/${candidateId}/reject`), {
      method: "POST",
      headers: this.headers(),
    });
    if (!resp.ok) throw new Error(await this.errorMessage(resp));
    return resp.json();
  }

  async securityPolicy(): Promise<SecurityPolicy> {
    const resp = await fetch(this.url("/security/policy"), { headers: this.headers() });
    if (!resp.ok) throw new Error(`security policy failed: ${resp.status}`);
    return resp.json();
  }
}

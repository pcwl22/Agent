/*
 * frontend/src/api.ts
 * Module purpose: TypeScript source for the contract review frontend. Keep exports typed and side effects explicit.
 */

import { authHeaders } from "./utils";
import type { HealthResponse, ReportListItem, ReviewJob, ReviewReport, ReviewStatus } from "./types";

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

  async downloadPdf(reportId: string): Promise<Blob> {
    const resp = await fetch(this.url(`/report/${reportId}/pdf`), { headers: this.headers() });
    if (!resp.ok) throw new Error(`download failed: ${resp.status}`);
    return resp.blob();
  }
}

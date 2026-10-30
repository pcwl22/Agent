/*
 * frontend/src/api.ts
 * Centralized HTTP client for the contract review frontend.
 */

import { authHeaders } from "./utils";
import type {
  AgentTask,
  ContractItem,
  AuthMeResponse,
  ContractTypeOption,
  CursorPage,
  EvaluationSummary,
  FeedbackSummary,
  Finding,
  HealthResponse,
  IterationRun,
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

const DEFAULT_TIMEOUT_MS = 20_000;
const UPLOAD_TIMEOUT_MS = 180_000;
const DOWNLOAD_TIMEOUT_MS = 120_000;
const EVALUATION_TIMEOUT_MS = 180_000;

type ResponseType = "json" | "blob" | "void";

interface RequestOptions extends RequestInit {
  auth?: boolean;
  responseType?: ResponseType;
  timeoutMs?: number;
}

interface ErrorBody {
  code?: unknown;
  detail?: unknown;
  message?: unknown;
  request_id?: unknown;
}

interface PdfDownloadData {
  schema_version: number;
  filename: string;
  media_type: string;
  size: number;
  sha256: string;
  data_base64: string;
}

function pdfDataBlob(payload: PdfDownloadData): Blob {
  const binary = atob(payload.data_base64);
  const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
  if (bytes.length !== payload.size) throw new Error("PDF 回退数据长度校验失败");
  if (bytes.length < 4 || String.fromCharCode(...bytes.slice(0, 4)) !== "%PDF") {
    throw new Error("PDF 回退数据格式无效");
  }
  return new Blob([bytes], { type: payload.media_type || "application/pdf" });
}

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
    public readonly code?: string,
    public readonly requestId?: string,
    public readonly retryAfterSeconds?: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function detailText(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object" && "msg" in item && typeof item.msg === "string") return item.msg;
        return "";
      })
      .filter(Boolean);
    if (messages.length) return messages.join("；");
  }
  return "";
}

export class ApiClient {
  constructor(public baseUrl: string, public legacyCredential = "") {}

  listContracts(limit = 50, cursor?: string | null, signal?: AbortSignal): Promise<CursorPage<ContractItem>> {
    const query = new URLSearchParams({ limit: String(limit) });
    if (cursor) query.set("cursor", cursor);
    return this.request(`/contracts?${query}`, { signal });
  }

  uploadContract(file: File, signal?: AbortSignal): Promise<ContractItem> {
    const body = new FormData();
    body.append("file", file);
    return this.request("/contracts/upload", { method: "POST", body, signal, timeoutMs: UPLOAD_TIMEOUT_MS });
  }

  reviewContract(contractId: string, perspective: ReviewPerspective, signal?: AbortSignal, idempotencyKey?: string): Promise<{ task_id: string; status: string }> {
    return this.request(`/contracts/${encodeURIComponent(contractId)}/review?review_perspective=${perspective}`, {
      method: "POST", signal, headers: idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined,
    });
  }

  getTask(taskId: string, signal?: AbortSignal): Promise<AgentTask> {
    return this.request(`/tasks/${encodeURIComponent(taskId)}`, { signal });
  }

  getContractReport(contractId: string, signal?: AbortSignal): Promise<ReviewReport> {
    return this.request(`/contracts/${encodeURIComponent(contractId)}/report`, { signal });
  }

  downloadReport(reportId: string, format: "markdown" | "docx", signal?: AbortSignal): Promise<Blob> {
    return this.request(`/report/${encodeURIComponent(reportId)}/export?format=${format}`, {
      responseType: "blob", signal, timeoutMs: DOWNLOAD_TIMEOUT_MS,
    });
  }

  private url(path: string): string {
    return `${this.baseUrl.replace(/\/$/, "")}${path}`;
  }

  private headers(extra?: HeadersInit): HeadersInit {
    return { ...authHeaders(this.legacyCredential), ...(extra ?? {}) };
  }

  private async errorFromResponse(resp: Response): Promise<ApiError> {
    const raw = await resp.text();
    let body: ErrorBody = {};
    if (raw) {
      try {
        body = JSON.parse(raw) as ErrorBody;
      } catch {
        body = { detail: raw };
      }
    }

    const detail = detailText(body.detail) || detailText(body.message) || `请求失败（HTTP ${resp.status}）`;
    const requestId =
      (typeof body.request_id === "string" ? body.request_id : undefined) ??
      resp.headers?.get("x-request-id") ??
      undefined;
    const code = typeof body.code === "string" ? body.code : undefined;
    const retryHeader = resp.headers?.get("Retry-After");
    const retryNumber = retryHeader && /^\d+$/.test(retryHeader) ? Number(retryHeader) : undefined;
    const retryAfter = retryNumber !== undefined && Number.isSafeInteger(retryNumber) && retryNumber > 0 ? retryNumber : undefined;
    const message = code === "job_queue_full" && resp.status === 429
      ? `${detail}${retryAfter ? ` 请至少等待 ${retryAfter} 秒后手动重试。` : " 请稍后手动重试。"}`
      : resp.status === 409
      ? `数据已被其他操作更新，请刷新后重试。${detail ? ` ${detail}` : ""}`
      : detail;
    return new ApiError(message, resp.status, code, requestId, retryAfter);
  }

  private async request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const {
      auth = true,
      responseType = "json",
      timeoutMs = DEFAULT_TIMEOUT_MS,
      signal: externalSignal,
      headers,
      ...init
    } = options;
    const controller = new AbortController();
    const abortFromExternal = () => controller.abort(externalSignal?.reason);
    if (externalSignal) {
      if (externalSignal.aborted) abortFromExternal();
      else externalSignal.addEventListener("abort", abortFromExternal, { once: true });
    }
    const timeout = globalThis.setTimeout(() => controller.abort("timeout"), timeoutMs);

    try {
      const resp = await fetch(this.url(path), {
        ...init,
        ...(this.legacyCredential ? {} : { credentials: "include" as RequestCredentials }),
        headers: auth ? this.headers(headers) : headers,
        signal: controller.signal,
      });
      if (!resp.ok) throw await this.errorFromResponse(resp);
      if (responseType === "void" || resp.status === 204) return undefined as T;
      if (responseType === "blob") return await resp.blob() as T;
      return await resp.json() as T;
    } catch (error) {
      if (error instanceof ApiError) throw error;
      if (controller.signal.aborted) {
        if (externalSignal?.aborted) throw new DOMException("请求已取消", "AbortError");
        throw new Error(`请求超时（${Math.ceil(timeoutMs / 1000)} 秒）`);
      }
      throw error;
    } finally {
      globalThis.clearTimeout(timeout);
      externalSignal?.removeEventListener("abort", abortFromExternal);
    }
  }

  health(signal?: AbortSignal): Promise<HealthResponse> {
    return this.request("/tenant-status", { signal });
  }

  authMe(signal?: AbortSignal): Promise<AuthMeResponse> {
    return this.request("/auth/me", { signal });
  }

  login(username: string, password: string): Promise<AuthMeResponse> {
    return this.request("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
  }

  logout(): Promise<{ ok: boolean }> {
    return this.request("/auth/logout", { method: "POST" });
  }

  listReports(limit?: number, cursor?: string | null): Promise<CursorPage<ReportListItem>> {
    const query = limit === undefined
      ? ""
      : `?limit=${encodeURIComponent(limit)}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`;
    return this.request(`/reports${query}`);
  }

  getReport(reportId: string): Promise<ReviewReport> {
    return this.request(`/report/${reportId}`);
  }

  deleteReport(reportId: string): Promise<void> {
    return this.request(`/report/${reportId}`, { method: "DELETE", responseType: "void" });
  }

  review(
    file: File,
    spanExtraction = false,
    reviewPerspective: ReviewPerspective = "neutral",
    signal?: AbortSignal,
  ): Promise<ReviewReport> {
    const form = new FormData();
    form.append("file", file);
    form.append("span_extraction", String(spanExtraction));
    form.append("review_perspective", reviewPerspective);
    return this.request("/review", {
      method: "POST",
      body: form,
      signal,
      timeoutMs: UPLOAD_TIMEOUT_MS,
    });
  }

  createReviewJob(
    file: File,
    spanExtraction = false,
    reviewPerspective: ReviewPerspective = "neutral",
    signal?: AbortSignal,
    idempotencyKey?: string,
  ): Promise<ReviewJob> {
    const form = new FormData();
    form.append("file", file);
    form.append("span_extraction", String(spanExtraction));
    form.append("review_perspective", reviewPerspective);
    return this.request("/review-jobs", {
      method: "POST",
      headers: idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined,
      body: form,
      signal,
      timeoutMs: UPLOAD_TIMEOUT_MS,
    });
  }

  getReviewJob(jobId: string, signal?: AbortSignal): Promise<ReviewJob> {
    return this.request(`/review-jobs/${jobId}`, { signal });
  }

  retryReviewJob(jobId: string, signal?: AbortSignal): Promise<ReviewJob> {
    return this.request(`/review-jobs/${encodeURIComponent(jobId)}/retry`, { method: "POST", signal });
  }

  updateFindingStatus(
    reportId: string,
    findingId: string,
    status: ReviewStatus,
    expectedRevision?: number,
  ): Promise<ReviewReport> {
    return this.request(`/report/${reportId}/finding/${findingId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status, expected_revision: expectedRevision }),
    });
  }

  addManualFinding(
    reportId: string,
    payload: ManualFindingPayload,
    expectedRevision?: number,
  ): Promise<ReviewReport> {
    return this.request(`/report/${reportId}/findings`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, expected_revision: expectedRevision }),
    });
  }

  updateClauseText(
    reportId: string,
    clauseId: string,
    text: string,
    findingId?: string,
    expectedRevision?: number,
  ): Promise<ReviewReport> {
    return this.request(`/report/${reportId}/clause/${clauseId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, finding_id: findingId, expected_revision: expectedRevision }),
    });
  }

  async downloadPdf(reportId: string, signal?: AbortSignal): Promise<Blob> {
    try {
      return await this.request(`/report/${reportId}/pdf`, {
        responseType: "blob",
        signal,
        timeoutMs: DOWNLOAD_TIMEOUT_MS,
      });
    } catch (error) {
      // 仅浏览器级 fetch 网络错误使用 Base64 回退。HTTP 错误和超时
      // 已包含服务端诊断或明确的取消语义,不能被第二次请求掩盖。
      if (!(error instanceof TypeError)) throw error;
      try {
        const payload = await this.request<PdfDownloadData>(`/report/${reportId}/pdf-data`, {
          signal,
          timeoutMs: DOWNLOAD_TIMEOUT_MS,
        });
        return pdfDataBlob(payload);
      } catch {
        // 回退也失败，抛出原始错误（更有诊断价值）
        throw error;
      }
    }
  }

  downloadModifiedContract(reportId: string, signal?: AbortSignal): Promise<Blob> {
    return this.request(`/report/${reportId}/contract-docx`, {
      responseType: "blob",
      signal,
      timeoutMs: DOWNLOAD_TIMEOUT_MS,
    });
  }

  listRules(): Promise<RuleItem[]> {
    return this.request("/rules");
  }

  listContractTypes(): Promise<ContractTypeOption[]> {
    return this.request("/contract-types");
  }

  updateRule(ruleId: string, patch: Partial<RuleItem>): Promise<RuleItem> {
    return this.request(`/rules/${ruleId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
  }

  deleteRule(ruleId: string): Promise<void> {
    return this.request(`/rules/${ruleId}`, { method: "DELETE", responseType: "void" });
  }

  saveRuleVersion(message: string): Promise<RuleVersion> {
    return this.request("/rules/versions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
    });
  }

  listRuleVersions(limit = 50, cursor?: string | null): Promise<CursorPage<RuleVersion>> {
    const suffix = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
    return this.request(`/rules/versions?limit=${limit}${suffix}`);
  }

  latestRuleVersionDiff(): Promise<RuleVersionDiff> {
    return this.request("/rules/versions/latest-diff");
  }

  rollbackRuleVersion(versionId: string): Promise<void> {
    return this.request(`/rules/versions/${versionId}/rollback`, { method: "POST", responseType: "void" });
  }

  deleteRuleVersion(versionId: string): Promise<void> {
    return this.request(`/rules/versions/${versionId}`, { method: "DELETE", responseType: "void" });
  }

  testRules(text: string, contractType?: string): Promise<Finding[]> {
    return this.request("/rules/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, contract_type: contractType || "auto" }),
    });
  }

  evaluationSummary(): Promise<EvaluationSummary> {
    return this.request("/evaluation/summary");
  }

  createEvaluationRun(): Promise<EvaluationSummary> {
    return this.request("/evaluation/runs", { method: "POST", timeoutMs: EVALUATION_TIMEOUT_MS });
  }

  resetEvaluationRuns(): Promise<void> {
    return this.request("/evaluation/runs", { method: "DELETE", responseType: "void" });
  }

  createRealSample(payload: {
    name: string;
    text: string;
    expected_rule_ids: string[];
    must_not_hit: string[];
    source_label: string;
    review_perspective: ReviewPerspective;
  }): Promise<RealSample> {
    return this.request("/evaluation/real-samples", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  updateRealSample(sampleId: string, payload: {
    name: string;
    text: string;
    expected_rule_ids: string[];
    must_not_hit: string[];
    source_label: string;
    review_perspective: ReviewPerspective;
  }): Promise<RealSample> {
    return this.request(`/evaluation/real-samples/${sampleId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  deleteRealSample(sampleId: string): Promise<void> {
    return this.request(`/evaluation/real-samples/${sampleId}`, { method: "DELETE", responseType: "void" });
  }

  listRealSamples(limit = 50, cursor?: string | null): Promise<CursorPage<RealSample>> {
    const suffix = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
    return this.request(`/evaluation/real-samples?limit=${limit}${suffix}`);
  }

  verifyRealSample(
    sampleId: string,
    split: "validation" | "holdout",
    expectedLabelFingerprint: string,
    expectedReviewPerspective: ReviewPerspective,
  ): Promise<RealSample> {
    return this.request(`/evaluation/real-samples/${sampleId}/verify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        split,
        expected_label_fingerprint: expectedLabelFingerprint,
        expected_review_perspective: expectedReviewPerspective,
      }),
    });
  }

  realSamplesSummary(): Promise<EvaluationSummary> {
    return this.request("/evaluation/real-samples/summary");
  }

  feedbackSummary(): Promise<FeedbackSummary> {
    return this.request("/feedback/summary");
  }

  ruleImprovements(): Promise<RuleImprovementItem[]> {
    return this.request("/feedback/rule-improvements");
  }

  convertRuleFeedbackToRealSample(ruleId: string): Promise<RealSample> {
    return this.request(`/feedback/rule-improvements/${ruleId}/real-sample`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
  }

  convertRuleFeedbackToCandidate(ruleId: string): Promise<RuleCandidateItem> {
    return this.request(`/feedback/rule-improvements/${ruleId}/rule-candidate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
  }

  listRuleCandidates(
    status: RuleCandidateItem["status"] | "all" = "open",
    limit = 50,
    cursor?: string | null,
  ): Promise<CursorPage<RuleCandidateItem>> {
    const suffix = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
    return this.request(
      `/feedback/rule-candidates?status=${encodeURIComponent(status)}&limit=${limit}${suffix}`,
    );
  }

  rejectRuleCandidate(candidateId: string): Promise<RuleCandidateDecisionResult> {
    return this.request(`/feedback/rule-candidates/${candidateId}/reject`, { method: "POST" });
  }

  securityPolicy(): Promise<SecurityPolicy> {
    return this.request("/security/policy");
  }

  createIteration(candidateId: string, mode: IterationRun["mode"] = "manual"): Promise<IterationRun> {
    return this.request("/iterations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ candidate_id: candidateId, mode }),
    });
  }

  listIterations(): Promise<IterationRun[]> {
    return this.request("/iterations");
  }

  getIteration(iterationId: string): Promise<IterationRun> {
    return this.request(`/iterations/${encodeURIComponent(iterationId)}`);
  }

  deleteIteration(iterationId: string): Promise<void> {
    return this.request(`/iterations/${encodeURIComponent(iterationId)}`, {
      method: "DELETE",
      responseType: "void",
    });
  }

  approveIteration(iterationId: string, actor: string): Promise<IterationRun> {
    return this.request(`/iterations/${encodeURIComponent(iterationId)}/approve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor }),
    });
  }

  rollbackIteration(iterationId: string, actor: string, reason: string): Promise<IterationRun> {
    return this.request(`/iterations/${encodeURIComponent(iterationId)}/rollback`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor, reason }),
    });
  }
}

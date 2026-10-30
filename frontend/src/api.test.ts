import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiClient, ApiError } from "./api";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("ApiClient unified requests", () => {
  it("preserves queue capacity codes and Retry-After without resubmitting", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify({ code: "job_queue_full", detail: "队列已满，文件保留" }), {
      status: 429, headers: { "Retry-After": "5", "X-Request-ID": "quota-request" },
    }));
    vi.stubGlobal("fetch", fetchMock);
    const client = new ApiClient("http://api");
    await expect(client.reviewContract("saved", "neutral", undefined, "same-intent")).rejects.toMatchObject({
      status: 429, code: "job_queue_full", retryAfterSeconds: 5, requestId: "quota-request",
      message: expect.stringContaining("5 秒后手动重试"),
    } satisfies Partial<ApiError>);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get("Idempotency-Key")).toBe("same-intent");
  });
  it("encodes contract/task identifiers and carries authentication and cancellation into exports", async () => {
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      expect(init?.signal).toBeInstanceOf(AbortSignal);
      expect(new Headers(init?.headers).get("X-API-Key")).toBe("test-key");
      return new Response("{}", { headers: { "Content-Type": "application/json" } });
    });
    vi.stubGlobal("fetch", fetchMock);
    const api = new ApiClient("http://api", "test-key");
    const controller = new AbortController();
    await api.listContracts(20, "cursor+value", controller.signal);
    await api.uploadContract(new File(["text"], "contract.txt"), controller.signal);
    await api.reviewContract("contract/id", "party_a", controller.signal);
    await api.getTask("task/id", controller.signal);
    await api.getContractReport("contract/id", controller.signal);
    await api.downloadReport("report/id", "docx", controller.signal);
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      "http://api/contracts?limit=20&cursor=cursor%2Bvalue", "http://api/contracts/upload",
      "http://api/contracts/contract%2Fid/review?review_perspective=party_a",
      "http://api/tasks/task%2Fid", "http://api/contracts/contract%2Fid/report",
      "http://api/report/report%2Fid/export?format=docx",
    ]);
  });
  it("rejects list failures instead of silently returning an empty collection", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ detail: "报告列表暂不可用" }), {
        status: 503,
        headers: { "Content-Type": "application/json" },
      })),
    );

    await expect(new ApiClient("http://api").listReports()).rejects.toThrow("报告列表暂不可用");
  });

  it("formats FastAPI validation details consistently", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({
        detail: [{ loc: ["body", "text"], msg: "字段不能为空", type: "value_error" }],
      }), {
        status: 422,
        headers: { "Content-Type": "application/json" },
      })),
    );

    await expect(new ApiClient("http://api").testRules("")).rejects.toThrow("字段不能为空");
  });

  it("turns revision conflicts into an actionable refresh message", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ detail: "revision conflict" }), {
        status: 409,
        headers: { "Content-Type": "application/json" },
      })),
    );

    await expect(
      new ApiClient("http://api").updateFindingStatus("report-1", "finding-1", "confirmed", 3),
    ).rejects.toThrow("请刷新后重试");
  });

  it("adds an abortable signal to requests so default timeouts can cancel them", async () => {
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      expect(init?.signal).toBeInstanceOf(AbortSignal);
      return new Response(JSON.stringify({ status: "ok", llm_enabled: false, auth_enabled: false, persistent_store: "memory" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    await new ApiClient("http://api").health();
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(fetchMock).toHaveBeenCalledWith(
      "http://api/tenant-status",
      expect.objectContaining({ headers: expect.objectContaining({}) }),
    );
  });

  it("aborts a stalled request when the default timeout expires", async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init?: RequestInit) => new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")), { once: true });
      })),
    );

    const assertion = expect(new ApiClient("http://api").health()).rejects.toThrow("请求超时（20 秒）");
    await vi.advanceTimersByTimeAsync(20_000);
    await assertion;
  });

  it("sends the caller-provided idempotency key for review job creation", async () => {
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      expect(new Headers(init?.headers).get("Idempotency-Key")).toBe("review-key-1");
      return new Response(JSON.stringify({
        job_id: "job-1",
        status: "queued",
        filename: "contract.txt",
        review_perspective: "neutral",
        attempts: 0,
        max_attempts: 3,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    await new ApiClient("http://api").createReviewJob(
      new File(["hello"], "contract.txt", { type: "text/plain" }),
      false,
      "neutral",
      undefined,
      "review-key-1",
    );
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("loads the authenticated actor and server-computed capabilities", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify({
      schema_version: 1,
      actor_id: "rule-admin-1",
      tenant_id: "tenant-a",
      credential_id: "credential-a",
      auth_method: "hashed_api_key",
      local_development: false,
      roles: ["system_admin"],
      scopes: ["rules:break_glass"],
      capabilities: {
        evaluation_write: false,
        evaluation_verify: false,
        rules_read: true,
        rules_test: true,
        rules_break_glass: true,
        rules_version_write: false,
        iteration_evaluate: false,
        iteration_read: false,
        iteration_deploy: false,
        iteration_approve: false,
        iteration_rollback: false,
      },
    }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }));
    vi.stubGlobal("fetch", fetchMock);

    const identity = await new ApiClient("http://api/", "secret").authMe();

    expect(identity.actor_id).toBe("rule-admin-1");
    expect(identity.capabilities.rules_break_glass).toBe(true);
    expect(fetchMock).toHaveBeenCalledWith(
      "http://api/auth/me",
      expect.objectContaining({
        headers: expect.objectContaining({ "X-API-Key": "secret" }),
      }),
    );
  });

  it("logs in and out with browser session cookies instead of an API key", async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => new Response(
      JSON.stringify(url.endsWith("/auth/logout") ? { ok: true } : {
        schema_version: 1,
        actor_id: "local-admin",
        tenant_id: "default",
        credential_id: "user:local-admin",
        auth_method: "session",
        local_development: false,
        roles: ["system_admin"],
        scopes: ["*"],
        capabilities: {},
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ));
    vi.stubGlobal("fetch", fetchMock);
    const client = new ApiClient("http://api");

    await client.login("local-admin", "password");
    await client.logout();

    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://api/auth/login", expect.objectContaining({
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: "local-admin", password: "password" }),
    }));
    expect(fetchMock).toHaveBeenNthCalledWith(2, "http://api/auth/logout", expect.objectContaining({
      method: "POST",
      credentials: "include",
    }));
  });

  it("uses the governed iteration endpoints for create, list, detail, approval, and rollback", async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      const body = url.endsWith("/iterations") ? [] : {
        iteration_id: "iter-1",
        candidate_id: "cand-1",
        mode: "manual",
        status: "awaiting_approval",
        baseline_revision: 4,
        policy: {},
        result: {},
        created_at: "2026-07-10T00:00:00Z",
        updated_at: "2026-07-10T00:00:00Z",
      };
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    const client = new ApiClient("http://api/", "secret");

    await client.createIteration("cand-1", "manual");
    await client.listIterations();
    await client.getIteration("iter-1");
    await client.deleteIteration("iter-1");
    await client.approveIteration("iter-1", "legal-approver");
    await client.rollbackIteration("iter-1", "release-manager", "canary regression");

    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      "http://api/iterations",
      "http://api/iterations",
      "http://api/iterations/iter-1",
      "http://api/iterations/iter-1",
      "http://api/iterations/iter-1/approve",
      "http://api/iterations/iter-1/rollback",
    ]);
    expect(fetchMock.mock.calls[0]?.[1]).toMatchObject({
      method: "POST",
      body: JSON.stringify({ candidate_id: "cand-1", mode: "manual" }),
    });
    expect(fetchMock.mock.calls[3]?.[1]).toMatchObject({
      method: "DELETE",
    });
    expect(fetchMock.mock.calls[4]?.[1]).toMatchObject({
      method: "POST",
      body: JSON.stringify({ actor: "legal-approver" }),
    });
    expect(fetchMock.mock.calls[5]?.[1]).toMatchObject({
      method: "POST",
      body: JSON.stringify({ actor: "release-manager", reason: "canary regression" }),
    });
    expect(new Headers(fetchMock.mock.calls[5]?.[1]?.headers).get("X-API-Key")).toBe("secret");
  });

  it("submits the server label fingerprint when verifying a real sample", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify({
      sample_id: "real-1",
      label_provenance: { status: "verified" },
    }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }));
    vi.stubGlobal("fetch", fetchMock);

    await new ApiClient("http://api/", "curator-key").verifyRealSample(
      "real-1",
      "holdout",
      "a".repeat(64),
      "party_b",
    );
    expect(fetchMock).toHaveBeenCalledWith(
      "http://api/evaluation/real-samples/real-1/verify",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          split: "holdout",
          expected_label_fingerprint: "a".repeat(64),
          expected_review_perspective: "party_b",
        }),
      }),
    );
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get("X-API-Key"))
      .toBe("curator-key");
  });

  it("falls back to JSON PDF data after a browser-level binary fetch failure", async () => {
    const pdfBytes = new TextEncoder().encode("%PDF-automation-safe");
    const dataBase64 = btoa(String.fromCharCode(...pdfBytes));
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        schema_version: 1,
        filename: "report-1.pdf",
        media_type: "application/pdf",
        size: pdfBytes.length,
        sha256: "unused-in-browser-test",
        data_base64: dataBase64,
      }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }));
    vi.stubGlobal("fetch", fetchMock);

    const blob = await new ApiClient("http://api", "secret").downloadPdf("report-1");

    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      "http://api/report/report-1/pdf",
      "http://api/report/report-1/pdf-data",
    ]);
    expect(blob.type).toBe("application/pdf");
    expect(await blob.text()).toBe("%PDF-automation-safe");
  });

  it("does not hide an HTTP PDF error behind the automation fallback", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ detail: "报告不存在" }), {
      status: 404,
      headers: { "Content-Type": "application/json" },
    }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(new ApiClient("http://api").downloadPdf("missing")).rejects.toThrow("报告不存在");
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("downloads the current modified contract as DOCX", async () => {
    let requestedUrl = "";
    const fetchMock = vi.fn(async (url: string | URL | Request) => {
      requestedUrl = String(url);
      return new Response("docx-data", {
      status: 200,
      headers: {
        "Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const blob = await new ApiClient("http://api", "secret")
      .downloadModifiedContract("report-1");

    expect(requestedUrl).toBe("http://api/report/report-1/contract-docx");
    expect(await blob.text()).toBe("docx-data");
  });
});

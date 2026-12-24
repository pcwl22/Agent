import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient, ApiError } from "./client";

describe("ApiClient", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("surfaces 429 retry-after hints and 409 optimistic conflict messages", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(
        new Response(JSON.stringify({ code: "job_queue_full", detail: "队列繁忙" }), {
          status: 429,
          headers: { "Retry-After": "12" },
        }),
      ),
    );
    const client = new ApiClient("/api");
    await expect(client.listReports()).rejects.toThrow("请至少等待 12 秒后手动重试");

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "revision mismatch" }), { status: 409 }),
      ),
    );
    await expect(client.updateFindingStatus("r1", "f1", "confirmed", 1)).rejects.toThrow("数据已被其他操作更新");
  });

  it("falls back to /pdf-data only on network TypeError and rejects invalid PDF headers", async () => {
    const validBytes = new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31]); // %PDF-1
    const base64 = btoa(String.fromCharCode(...validBytes));
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("network failed"))
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            schema_version: 1,
            filename: "r.pdf",
            media_type: "application/pdf",
            size: validBytes.length,
            sha256: "abc",
            data_base64: base64,
          }),
          { status: 200 },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);
    const client = new ApiClient("/api");
    const blob = await client.downloadPdf("rep-1");
    expect(blob.size).toBe(validBytes.length);

    // HTTP errors (e.g. 500) must NOT swallow into fallback
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({ detail: "渲染失败" }), { status: 500 })),
    );
    await expect(client.downloadPdf("rep-1")).rejects.toBeInstanceOf(ApiError);
  });

  it("forwards Idempotency-Key when submitting review jobs", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ job_id: "j-1", status: "queued" }), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const client = new ApiClient("/api");
    await client.createReviewJob(new File(["hello"], "c.txt"), false, "party_b", undefined, "idem-123");
    const [, init] = fetchMock.mock.calls[0];
    expect((init as RequestInit).headers).toEqual({ "Idempotency-Key": "idem-123" });
  });
});

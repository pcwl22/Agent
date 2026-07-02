/*
 * frontend/src/utils.test.ts
 * Module purpose: TypeScript source for the contract review frontend. Keep exports typed and side effects explicit.
 */

import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "./api";
import { authHeaders, filterFindings, pdfFilename } from "./utils";
import type { Finding } from "./types";

function finding(id: string, risk: Finding["risk_level"], status: Finding["review_status"] = "pending"): Finding {
  return {
    id,
    risk_level: risk,
    review_status: status,
    finding_type: "risky_clause",
    title: id,
    detail: "",
    suggestion: "",
    evidence: { source_type: "rule" },
  };
}

describe("frontend utils", () => {
  it("builds auth headers only when key exists", () => {
    expect(authHeaders("")).toEqual({});
    expect(authHeaders("secret")).toEqual({ "X-API-Key": "secret" });
  });

  it("filters and sorts findings", () => {
    const out = filterFindings(
      [finding("low", "low"), finding("high", "high", "confirmed"), finding("medium", "medium")],
      new Set(["high", "medium"]),
      null,
    );
    expect(out.map((f) => f.id)).toEqual(["high", "medium"]);
  });

  it("sanitizes pdf filenames", () => {
    expect(pdfFilename({ contract_name: "合同/a:b" })).toBe("合同_a_b.pdf");
    expect(pdfFilename({ contract_name: "x.pdf" })).toBe("x.pdf");
  });
});

describe("ApiClient", () => {
  it("passes api key and builds report url", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({ report_id: "rpt-1" }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const client = new ApiClient("http://api/", "secret");
    await client.getReport("rpt-1");

    expect(fetchMock).toHaveBeenCalledWith("http://api/report/rpt-1", {
      headers: { "X-API-Key": "secret" },
    });
    vi.unstubAllGlobals();
  });
});

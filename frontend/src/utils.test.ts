/*
 * frontend/src/utils.test.ts
 * Module purpose: TypeScript source for the contract review frontend. Keep exports typed and side effects explicit.
 */

import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "./api";
import { ruleBelongsToContractType } from "./ruleDisplay";
import { authHeaders, filterFindings, isClauseAnchoredFinding, pdfFilename } from "./utils";
import type { Finding, RuleItem } from "./types";

function finding(
  id: string,
  risk: Finding["risk_level"],
  status: Finding["review_status"] = "pending",
  overrides: Partial<Finding> = {},
): Finding {
  return {
    id,
    risk_level: risk,
    review_status: status,
    finding_type: "risky_clause",
    title: id,
    detail: "",
    suggestion: "",
    evidence: { source_type: "rule" },
    ...overrides,
  };
}

function rule(overrides: Partial<RuleItem>): RuleItem {
  return {
    id: "R-TEST",
    display_id: "TEST",
    language: "zh",
    name: "测试规则",
    type: "presence",
    finding_type: "missing_clause",
    risk_level: "medium",
    enabled: true,
    reference: "",
    suggestion: "",
    keywords: [],
    any_of: [],
    none_of: [],
    capture_hint: "",
    value_kind: "",
    unit_label: "",
    compare: "",
    contract_types: [],
    exclude_contract_types: [],
    applicable_contract_types: [],
    ...overrides,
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

  it("routes machine findings with clause ids to the source text panel", () => {
    expect(isClauseAnchoredFinding(finding("matched-rule", "medium", "pending", { clause_id: "c-001" }))).toBe(true);
    expect(
      isClauseAnchoredFinding(
        finding("llm-finding", "medium", "pending", {
          clause_id: "c-001",
          evidence: { source_type: "llm" },
        }),
      ),
    ).toBe(true);
    expect(isClauseAnchoredFinding(finding("missing-rule", "medium", "pending", { clause_id: null }))).toBe(false);
    expect(
      isClauseAnchoredFinding(
        finding("manual-finding", "medium", "pending", {
          clause_id: "c-001",
          evidence: { source_type: "manual" },
        }),
      ),
    ).toBe(false);
  });
});

describe("rule display helpers", () => {
  it("classifies rules by explicit contract type ownership", () => {
    expect(ruleBelongsToContractType(rule({}), "general_commercial")).toBe(true);
    expect(ruleBelongsToContractType(rule({}), "lease")).toBe(false);
    expect(ruleBelongsToContractType(rule({ exclude_contract_types: ["general_commercial"] }), "general_commercial")).toBe(false);
    expect(ruleBelongsToContractType(rule({ contract_types: ["lease"] }), "lease")).toBe(true);
    expect(ruleBelongsToContractType(rule({ contract_types: ["lease"] }), "general_commercial")).toBe(false);
    expect(ruleBelongsToContractType(rule({ contract_types: ["lease"] }), "labor")).toBe(false);
    expect(ruleBelongsToContractType(rule({ contract_types: ["lease"], exclude_contract_types: ["lease"] }), "lease")).toBe(false);
    expect(ruleBelongsToContractType(rule({ contract_types: ["lease"] }), "all")).toBe(true);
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
      signal: expect.any(AbortSignal),
    });
    vi.unstubAllGlobals();
  });

  it("deletes a real sample with DELETE and auth headers", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({ status: "deleted" }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const client = new ApiClient("http://api/", "secret");
    await client.deleteRealSample("real-1");

    expect(fetchMock).toHaveBeenCalledWith("http://api/evaluation/real-samples/real-1", {
      method: "DELETE",
      headers: { "X-API-Key": "secret" },
      signal: expect.any(AbortSignal),
    });
    vi.unstubAllGlobals();
  });

  it("loads evaluation summary without recording and resets evaluation runs", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({ cases: 0, trend: [] }),
      text: async () => "",
    }));
    vi.stubGlobal("fetch", fetchMock);

    const client = new ApiClient("http://api/", "secret");
    await client.evaluationSummary();
    await client.createEvaluationRun();
    await client.resetEvaluationRuns();

    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://api/evaluation/summary", {
      headers: { "X-API-Key": "secret" },
      signal: expect.any(AbortSignal),
    });
    expect(fetchMock).toHaveBeenNthCalledWith(2, "http://api/evaluation/runs", {
      method: "POST",
      headers: { "X-API-Key": "secret" },
      signal: expect.any(AbortSignal),
    });
    expect(fetchMock).toHaveBeenNthCalledWith(3, "http://api/evaluation/runs", {
      method: "DELETE",
      headers: { "X-API-Key": "secret" },
      signal: expect.any(AbortSignal),
    });
    vi.unstubAllGlobals();
  });

  it("posts a manual finding to a report", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({ report_id: "rpt-1", findings: [] }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const client = new ApiClient("http://api/", "secret");
    await client.addManualFinding("rpt-1", {
      title: "人工补充风险",
      detail: "机器未识别。",
      suggestion: "补充条款。",
      risk_level: "medium",
      finding_type: "unfavorable",
      clause_id: "c-001",
      quote: "原文",
      review_status: "confirmed",
    });

    expect(fetchMock).toHaveBeenCalledWith("http://api/report/rpt-1/findings", {
      method: "POST",
      headers: { "X-API-Key": "secret", "Content-Type": "application/json" },
      body: JSON.stringify({
        title: "人工补充风险",
        detail: "机器未识别。",
        suggestion: "补充条款。",
        risk_level: "medium",
        finding_type: "unfavorable",
        clause_id: "c-001",
        quote: "原文",
        review_status: "confirmed",
      }),
      signal: expect.any(AbortSignal),
    });
    vi.unstubAllGlobals();
  });

  it("converts feedback into a real sample and rule candidate", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({ sample_id: "real-1", candidate_id: "cand-1" }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const client = new ApiClient("http://api/", "secret");
    await client.convertRuleFeedbackToRealSample("R-TEST");
    await client.convertRuleFeedbackToCandidate("R-TEST");

    expect(fetchMock).toHaveBeenNthCalledWith(1, "http://api/feedback/rule-improvements/R-TEST/real-sample", {
      method: "POST",
      headers: { "X-API-Key": "secret", "Content-Type": "application/json" },
      body: JSON.stringify({}),
      signal: expect.any(AbortSignal),
    });
    expect(fetchMock).toHaveBeenNthCalledWith(2, "http://api/feedback/rule-improvements/R-TEST/rule-candidate", {
      method: "POST",
      headers: { "X-API-Key": "secret", "Content-Type": "application/json" },
      body: JSON.stringify({}),
      signal: expect.any(AbortSignal),
    });
    vi.unstubAllGlobals();
  });

  it("surfaces FastAPI detail text for feedback conversion errors", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: false,
      status: 400,
      text: async () => JSON.stringify({ detail: "没有可沉淀的人工反馈片段" }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const client = new ApiClient("http://api/", "secret");

    await expect(client.convertRuleFeedbackToRealSample("R-TEST")).rejects.toThrow("没有可沉淀的人工反馈片段");
    vi.unstubAllGlobals();
  });

  it("lists generated rule candidates", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({
        items: [{ candidate_id: "cand-1" }],
        next_cursor: "next/page",
        has_more: true,
      }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const client = new ApiClient("http://api/", "secret");
    const candidates = await client.listRuleCandidates();

    expect(candidates.items).toEqual([{ candidate_id: "cand-1" }]);
    expect(candidates.next_cursor).toBe("next/page");
    expect(fetchMock).toHaveBeenCalledWith(
      "http://api/feedback/rule-candidates?status=open&limit=50",
      {
      headers: { "X-API-Key": "secret" },
      signal: expect.any(AbortSignal),
      },
    );
    vi.unstubAllGlobals();
  });

  it("does not expose legacy candidate acceptance and still rejects candidates", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({ message: "ok" }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const client = new ApiClient("http://api/", "secret");
    await client.rejectRuleCandidate("cand-2");

    expect("acceptRuleCandidate" in client).toBe(false);
    expect(fetchMock).toHaveBeenCalledWith("http://api/feedback/rule-candidates/cand-2/reject", {
      method: "POST",
      headers: { "X-API-Key": "secret" },
      signal: expect.any(AbortSignal),
    });
    vi.unstubAllGlobals();
  });

  it("deletes a rule version", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({ status: "deleted" }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const client = new ApiClient("http://api/", "secret");
    await client.deleteRuleVersion("rules-1");

    expect(fetchMock).toHaveBeenCalledWith("http://api/rules/versions/rules-1", {
      method: "DELETE",
      headers: { "X-API-Key": "secret" },
      signal: expect.any(AbortSignal),
    });
    vi.unstubAllGlobals();
  });

  it("loads latest rule version diff", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({
        added: [],
        removed: [],
        modified: [],
        summary: { added: 1, removed: 0, modified: 0 },
      }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const client = new ApiClient("http://api/", "secret");
    const diff = await client.latestRuleVersionDiff();

    expect(diff.summary.added).toBe(1);
    expect(fetchMock).toHaveBeenCalledWith("http://api/rules/versions/latest-diff", {
      headers: { "X-API-Key": "secret" },
      signal: expect.any(AbortSignal),
    });
    vi.unstubAllGlobals();
  });

  it("deletes a runtime rule", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({ status: "deleted" }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const client = new ApiClient("http://api/", "secret");
    await client.deleteRule("R-TEST");

    expect(fetchMock).toHaveBeenCalledWith("http://api/rules/R-TEST", {
      method: "DELETE",
      headers: { "X-API-Key": "secret" },
      signal: expect.any(AbortSignal),
    });
    vi.unstubAllGlobals();
  });
});

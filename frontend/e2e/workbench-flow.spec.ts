import { expect, test } from "@playwright/test";
import { createVisualApiState, visualIdentity } from "./support/visual";

const baseReport = {
  report_id: "rep-wb-01",
  risk_score: 50,
  schema_version: "1.4",
  revision: 1,
  contract_name: "payment_penalty_contract.txt",
  contract_type: "软件服务协议",
  review_perspective: "party_b",
  created_at: "2026-10-27T04:00:00Z",
  updated_at: "2026-10-27T04:00:00Z",
  source_sha256: "a".repeat(64),
  current_text_sha256: "b".repeat(64),
  modification_history: [],
  parser_version: "1.0",
  rule_version: "v1",
  rule_revision: 1,
  rule_artifact_sha256: "c".repeat(64),
  rule_artifact_status: "signed",
  rule_artifact_key_id: "key-1",
  llm_provider: "local",
  llm_model: "rules-only",
  prompt_version: "v1",
  llm_stats: {},
  pipeline_status: "complete",
  degraded_steps: [],
  error_codes: [],
  rule_engine_executed: true,
  full_text: "甲方应在收到发票后120日内付款。违约金按35%支付。",
  clauses: [
    { id: "c-1", index: 0, heading: "第一条 付款", text: "甲方应在收到发票后120日内付款。", char_start: 0, char_end: 17 },
    { id: "c-2", index: 1, heading: "第二条 违约责任", text: "任一方逾期应按35%支付违约金。", char_start: 18, char_end: 34 },
  ],
  findings: [
    {
      id: "f-1",
      finding_type: "risky_clause",
      risk_level: "high",
      title: "付款账期过长",
      detail: "120 日账期显著高于常规 60 日标准。",
      suggestion: "调整为收到发票后 60 日内支付。",
      clause_id: "c-1",
      review_status: "pending",
      evidence: { source_type: "rule", rule_id: "R-PAY-120", quote: "120日内付款" },
      metadata: { rewrite_suggestion: "甲方应在收到发票后60日内付款。" },
      legal_basis: [{ source: "公司付款规范", section: "第五条", excerpt: "账期一般不超过六十日。" }],
    },
  ],
  summary: { high: 1, medium: 0, low: 0, info: 0, total: 1 },
  trace: [
    { step: "document_agent", detail: "解析 2 条条款", status: "completed", duration_ms: 42, timestamp: "2026-10-27T04:00:00Z" },
    { step: "risk_agent", detail: "命中 1 项高危风险", status: "completed", duration_ms: 95, timestamp: "2026-10-27T04:00:01Z" },
  ],
};

test("workbench demo presets, three-pane review, live clause Diff drawer, and exports", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });

  let currentReport = structuredClone(baseReport);
  const state = createVisualApiState();

  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api/, "");
    const method = route.request().method();

    if (path === "/tenant-status") return route.fulfill({ contentType: "application/json", body: JSON.stringify(state.health) });
    if (path === "/auth/me") return route.fulfill({ contentType: "application/json", body: JSON.stringify(visualIdentity) });
    if (path === "/security/policy") return route.fulfill({ contentType: "application/json", body: JSON.stringify({ auth_enabled: true }) });
    if (path === "/reports") return route.fulfill({ contentType: "application/json", body: JSON.stringify({ items: [], next_cursor: null, has_more: false }) });

    if (path === "/review" && method === "POST") {
      return route.fulfill({ contentType: "application/json", body: JSON.stringify(currentReport) });
    }
    if (path === `/report/${currentReport.report_id}` && method === "GET") {
      return route.fulfill({ contentType: "application/json", body: JSON.stringify(currentReport) });
    }
    if (path === `/report/${currentReport.report_id}/clause/c-1` && method === "PATCH") {
      const body = route.request().postDataJSON() as { text: string };
      currentReport = {
        ...currentReport,
        revision: 2,
        clauses: [
          { ...currentReport.clauses[0], text: body.text },
          currentReport.clauses[1],
        ],
        findings: [{ ...currentReport.findings[0], review_status: "resolved" }],
        modification_history: [
          {
            clause_id: "c-1",
            old_text: "甲方应在收到发票后120日内付款。",
            new_text: body.text,
            revision: 2,
            updated_at: "2026-10-27T04:05:00Z",
          },
        ],
      };
      return route.fulfill({ contentType: "application/json", body: JSON.stringify(currentReport) });
    }
    if (path === `/report/${currentReport.report_id}/contract-docx`) {
      return route.fulfill({ contentType: "application/vnd.openxmlformats-officedocument.wordprocessingml.document", body: "docx" });
    }
    return route.fulfill({ contentType: "application/json", body: "{}" });
  });

  await page.goto("/workbench");

  // 1. Load demo preset & verify perspective switch
  const syncBtn = page.getByRole("button", { name: "同步审查" });
  await expect(syncBtn).toBeDisabled();
  await page.getByRole("button", { name: /付款违约与高额违约金/ }).click();
  await expect(page.locator(".drop-title")).toHaveText("payment_penalty_contract.txt");
  await expect(page.getByRole("radio", { name: "乙方" })).toBeChecked();
  await expect(syncBtn).toBeEnabled();

  // 2. Execute sync review -> transitions to three-pane workbench
  await syncBtn.click();
  await expect(page).toHaveURL(/\/workbench\/rep-wb-01$/);
  await expect(page.locator(".document-reader-card")).toBeVisible();
  await expect(page.locator(".findings-workspace-card")).toBeVisible();
  await expect(page.locator(".document-reader-card .span-highlight")).toContainText("120日内付款");
  await expect(page.locator(".findings-summary-panel canvas")).toBeVisible();

  // 3. Open Clause Diff Drawer, apply AI rewrite suggestion, inspect diff, and save
  await page.getByRole("button", { name: "修改与 Diff" }).click();
  await expect(page.locator(".diff-rendered-box")).toBeVisible();
  await page.getByRole("button", { name: "一键填入整改建议" }).click();
  await expect(page.locator(".diff-rendered-box .diff-removed")).toContainText("120");
  await expect(page.locator(".diff-rendered-box .diff-added")).toContainText("60");
  await page.getByRole("button", { name: "保存修改" }).click();

  await expect(page.locator(".workbench-toolbar-card")).toContainText("rev.2");
  await expect(page.locator(".document-reader-card")).toContainText("60日内付款");

  // 4. Open Trace & Modification History Drawer
  await page.getByRole("button", { name: /Trace \/ 修订记录 \(1\)/ }).click();
  await expect(page.getByText("document_agent")).toBeVisible();
  await page.locator(".t-tabs__nav-item").getByText(/条款修订记录/).click();
  await expect(page.locator(".history-diff .diff-added")).toContainText("60");

  expect(errors).toEqual([]);
});

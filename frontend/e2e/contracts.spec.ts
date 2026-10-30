import { expect, test, type Page } from "@playwright/test";

const report = {
  report_id: "report-contract", schema_version: "1.4", revision: 1,
  contract_name: "测试采购合同", contract_type: "采购合同", review_perspective: "neutral",
  created_at: "2026-09-30T00:00:00Z", pipeline_status: "complete", degraded_steps: [], error_codes: [],
  risk_score: 25, full_text: "付款期限为九十日。", trace: [],
  clauses: [{ id: "c-001", index: 0, heading: "第一条 付款", text: "付款期限为九十日。", char_start: 0, char_end: 9 }],
  findings: [{
    id: "finding-1", finding_type: "risky_clause", risk_level: "high", title: "付款期限需要复核",
    detail: "付款期限超过内部标准。", suggestion: "约定六十日内付款。", clause_id: "c-001", review_status: "pending",
    evidence: { source_type: "rule", rule_id: "R-PAYMENT", reference: "付款制度", quote: "付款期限为九十日。" },
    legal_basis: [{ source: "采购管理制度", section: "第三条", excerpt: "应在验收合格后六十日内付款。" }],
    metadata: {},
  }],
  summary: { total: 1, high: 1, medium: 0, low: 0, info: 0 },
};

async function mockApi(page: Page) {
  const state = { uploaded: false, phase: 0, taskReads: 0, exportFormats: [] as string[] };
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api/, "");
    const contract = {
      contract_id: "contract-1", filename: "采购合同_" + "长期合作付款约定".repeat(8) + ".txt",
      status: state.phase >= 4 ? "completed" : "reviewing", contract_type: "采购合同", created_at: report.created_at,
      latest_task_id: "task-1", task_status: state.phase >= 4 ? "succeeded" : "running",
      report_id: state.phase >= 4 ? report.report_id : null,
    };
    let payload: unknown = {};
    if (path === "/auth/me") payload = {
      schema_version: 1, actor_id: "reviewer", tenant_id: "tenant-a", credential_id: "test", auth_method: "test",
      local_development: false, roles: ["reviewer"], scopes: ["contract:review"], capabilities: { contract_review: true },
    };
    else if (path === "/tenant-status") payload = { status: "ok", llm_enabled: false, auth_enabled: true, rules_ready: true, rule_count: 40, persistent_store: "test" };
    else if (path === "/reports") payload = { items: [], next_cursor: null, has_more: false };
    else if (path === "/contract-types") payload = [{ value: "all", label: "全部合同" }];
    else if (path === "/contracts/upload") { state.uploaded = true; payload = contract; }
    else if (path === "/contracts/contract-1/review") payload = { task_id: "task-1", status: "queued" };
    else if (path === "/contracts") payload = { items: state.uploaded ? [contract] : [], has_more: false, next_cursor: null };
    else if (path === "/tasks/task-1") {
      state.taskReads++;
      payload = {
        task_id: "task-1", status: state.phase >= 4 ? "succeeded" : "running", current_agent: null,
        agents: ["document_agent", "clause_agent", "risk_agent", "report_agent"].map((name, i) => ({
          name, status: i < state.phase ? "completed" : i === state.phase ? "running" : "waiting",
          duration_ms: i < state.phase ? 125 : null,
        })), report_id: state.phase >= 4 ? report.report_id : null,
      };
    } else if (path === "/report/report-contract" || path === "/contracts/contract-1/report") payload = report;
    else if (path === "/report/report-contract/export") {
      const format = url.searchParams.get("format")!;
      state.exportFormats.push(format);
      await route.fulfill({ contentType: format === "markdown" ? "text/markdown" : "application/vnd.openxmlformats-officedocument.wordprocessingml.document", body: "fixture download" });
      return;
    }
    await route.fulfill({ contentType: "application/json", body: JSON.stringify(payload) });
  });
  return state;
}

for (const width of [1440, 390]) {
  test(`contract upload, agent progress and report exports at ${width}px`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (err) => errors.push(err.message));
    page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
    const state = await mockApi(page);
    await page.goto("/#/contracts");
    await page.getByLabel("合同文件").setInputFiles({ name: "contract.txt", mimeType: "text/plain", buffer: Buffer.from("付款期限为九十日。") });
    await page.getByRole("button", { name: "上传并开始审查" }).click();
    await expect(page).toHaveURL(/#\/contracts\/task-1$/);
    const panel = page.getByRole("region", { name: "Agent 执行状态" });
    await expect(panel.locator(".agent-step.running")).toContainText("文档解析");
    for (let phase = 1; phase <= 4; phase++) {
      state.phase = phase;
      await panel.getByRole("button", { name: "刷新进度" }).click();
      await expect(panel.locator(".agent-step.completed")).toHaveCount(phase);
    }
    await expect(panel).toContainText("0.13 秒");
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
    await page.screenshot({ path: testInfo.outputPath("contracts.png"), fullPage: true });
    await panel.getByRole("button", { name: "打开审查报告" }).click();
    await expect(page.locator(".risk-score-note")).toContainText("25/100");
    await page.locator(".finding-card > summary").click();
    await expect(page.locator(".findings-pane .legal-basis-list")).toBeVisible();
    await expect(page.locator(".findings-pane .legal-basis-list")).toContainText("采购管理制度");
    await page.locator(".clause-rule-hits > summary").click();
    await expect(page.locator(".document-pane .legal-basis-list")).toBeVisible();
    await expect(page.locator(".document-pane .legal-basis-list")).toContainText("应在验收合格后六十日内付款。");
    for (const [name, suffix] of [["导出 Markdown", ".md"], ["导出报告 DOCX", ".docx"]]) {
      const download = page.waitForEvent("download");
      await page.getByRole("button", { name, exact: true }).click();
      expect((await download).suggestedFilename()).toContain(suffix);
    }
    expect(state.exportFormats).toEqual(["markdown", "docx"]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
    await page.screenshot({ path: testInfo.outputPath("report.png"), fullPage: true });
    expect(errors).toEqual([]);
  });
}

test("a deep-linked task resumes after reload and stops polling after navigation", async ({ page }) => {
  const state = await mockApi(page);
  await page.goto("/#/contracts/task-1");
  await expect(page.locator(".agent-step.running")).toHaveCount(1);
  const before = state.taskReads;
  await page.reload();
  await expect.poll(() => state.taskReads).toBeGreaterThan(before);
  await page.getByRole("button", { name: "系统设置", exact: true }).click();
  await expect(page).toHaveURL(/#\/settings$/);
  const stoppedAt = state.taskReads;
  await page.waitForTimeout(2_200);
  expect(state.taskReads).toBe(stoppedAt);
});

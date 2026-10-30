import { expect, test, type Page } from "@playwright/test";
import { writeFile } from "node:fs/promises";

const frontendUrl = process.env.USER_SIM_FRONTEND_URL ?? "http://127.0.0.1:18096";
const apiBase = `${frontendUrl}/api`;
const username = process.env.USER_SIM_MAKER_USERNAME ?? "contract-maker-1";
const password = process.env.USER_SIM_MAKER_PASSWORD ?? "";
let lastLoginAt = 0;

// Browser tests use a real isolated backend. They never manufacture holdout labels.
test.use({ trace: "off", video: "on", viewport: { width: 1280, height: 800 } });
test.setTimeout(120_000);

async function watermark(page: Page) {
  await page.evaluate(() => {
    let badge = document.getElementById("risk-simulation-badge");
    if (!badge) {
      badge = document.createElement("div");
      badge.id = "risk-simulation-badge";
      document.body.append(badge);
    }
    badge.textContent = "自动化用户测试 · 合成合同 · 隔离环境";
    Object.assign(badge.style, { position: "fixed", bottom: "10px", right: "10px", zIndex: "99999",
      background: "#692222", color: "white", padding: "8px 12px", borderRadius: "6px",
      font: "bold 13px sans-serif", pointerEvents: "none" });
  });
}

async function login(page: Page) {
  if (!password) throw new Error("Configure isolated user-simulation credentials before running.");
  await page.goto(`${frontendUrl}/#/settings`);
  await watermark(page);
  await page.getByLabel("API 地址", { exact: true }).fill(apiBase);
  await page.getByRole("button", { name: "保存配置", exact: true }).click();
  await page.getByLabel("用户名", { exact: true }).fill(username);
  await page.getByLabel("密码", { exact: true }).fill(password);
  // Production Nginx allows 10 logins/minute. Pace legitimate simulated users.
  const delay = Math.max(0, lastLoginAt + 6100 - Date.now());
  if (delay) await new Promise((resolve) => setTimeout(resolve, delay));
  lastLoginAt = Date.now();
  const [response] = await Promise.all([
    page.waitForResponse((r) => r.url().endsWith("/auth/login") && r.request().method() === "POST"),
    page.getByRole("button", { name: "登录", exact: true }).click(),
  ]);
  expect(response.status()).toBe(200);
  expect((await response.json()).actor_id).toBe(username);
  await expect(page).toHaveURL(/\/#\/$/);
  await watermark(page);
}

function contract(body: string) {
  return [
    "【自动化用户测试合成合同，非真实合同，非人工标注】",
    "技术服务合同",
    "第一条 甲方与乙方约定技术服务内容，乙方交付服务成果，价款十万元。",
    `第二条 ${body}`,
    "第三条 双方承担约定的违约责任，本合同有效期一年，自签署之日起生效。",
    "第四条 争议协商不成向约定人民法院提起诉讼。",
    "第五条 双方应保密，约定不可抗力通知义务，保留审计检查记录及保险凭证。",
  ].join("\n");
}

const cases = [
  { id: "mixed-risk", name: "多付款与分档违约金", perspective: "neutral", body:
    "第一期收到发票后30日内付款。第二期验收后１２０日内付款。迟延交付应支付合同总额35%的违约金。拒绝履约应支付合同总额150%的违约金。违约金金额为应补偿金额的20%，并按每日百分之零点零五加收滞纳金。",
    payment: 120, penalty: 150, daily: null, unilateral: null },
  { id: "safe-boundaries", name: "付款及中文小数安全边界", perspective: "neutral", body:
    "第一期收到发票后30日内付款。第二期验收后60日内付款。违约金金额为应补偿金额的20%，并按每日百分之零点零五加收滞纳金。",
    payment: null, penalty: null, daily: null, unilateral: null },
  { id: "own-right", name: "我方权利不受无关义务影响", perspective: "party_a", body:
    "甲方有权单方调整服务范围。甲方应妥善保存验收记录。",
    payment: null, penalty: null, daily: null, unilateral: null },
  { id: "party-a", name: "甲方视角识别后续乙方权利", perspective: "party_a", body:
    "甲方有权单方调整服务范围。乙方有权单方调整服务范围。",
    payment: null, penalty: null, daily: null, unilateral: "乙方" },
  { id: "party-b", name: "乙方视角识别后续甲方权利", perspective: "party_b", body:
    "乙方有权单方调整服务范围。甲方有权单方调整服务范围。",
    payment: null, penalty: null, daily: null, unilateral: "甲方" },
  { id: "daily-rate", name: "日费率与总额比例分离", perspective: "neutral", body:
    "违约金金额为应补偿金额的20%，并按每日千分之一加收滞纳金。",
    payment: null, penalty: null, daily: 0.1, unilateral: null },
  { id: "alternate-pattern", name: "不同正则中的后续付款风险", perspective: "neutral", body:
    "第一期收到发票后30日内付款。第二期付款周期为120天。",
    payment: 120, penalty: null, daily: null, unilateral: null },
];

for (const scenario of cases) {
  test(`用户模拟：${scenario.name}`, async ({ page }, testInfo) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await login(page);
    await page.getByRole("button", { name: "审查工作台", exact: true }).click();
    const filename = `SYNTHETIC-${scenario.id}-${Date.now()}.txt`;
    await page.locator('input[type="file"]').setInputFiles({
      name: filename, mimeType: "text/plain",
      buffer: Buffer.from(contract(scenario.body), "utf8"),
    });
    const roleName = { neutral: "中立", party_a: "甲方", party_b: "乙方" }[scenario.perspective]!;
    await page.getByRole("radio", { name: roleName, exact: true }).click();
    const [response] = await Promise.all([
      page.waitForResponse((r) => new URL(r.url()).pathname === "/api/review" && r.request().method() === "POST"),
      page.getByRole("button", { name: "同步审查", exact: true }).click(),
    ]);
    expect(response.ok()).toBe(true);
    const report = await response.json();
    expect(report.pipeline_status).toBe("complete");
    expect(report.rule_version).toMatch(/^rules-/);
    expect(report.rule_artifact_status).toBe("signed");
    expect(report.rule_artifact_key_id).toBe("risk-user-simulation-20261001");
    expect(report.review_perspective).toBe(scenario.perspective);
    expect(report.llm_stats.enabled).toBe(false);
    await expect(page.locator(".summary-band")).toBeVisible();
    for (const [ruleId, expectedValue] of [
      ["R-PATTERN-PAYMENT-CYCLE", scenario.payment],
      ["R-PATTERN-PENALTY-RATE-TOTAL", scenario.penalty],
      ["R-PATTERN-PENALTY-RATE-DAILY", scenario.daily],
    ] as const) {
      const hits = report.findings.filter((item: any) => item.evidence.rule_id === ruleId);
      expect(hits.length).toBe(expectedValue === null ? 0 : 1);
      if (expectedValue !== null) {
        expect(hits[0].metadata.threshold_value).toBeCloseTo(expectedValue);
        await expect(page.locator(".findings-pane .finding-card").filter({ hasText: hits[0].title })).toHaveCount(1);
      }
    }
    const rights = report.findings.filter((item: any) => item.evidence.rule_id === "R-PATTERN-UNILATERAL-CHANGE");
    expect(rights.length).toBe(scenario.unilateral === null ? 0 : 1);
    if (scenario.unilateral !== null) {
      const finding = rights[0];
      expect(finding.metadata.impacted_side).toBe("self");
      const clause = report.clauses.find((item: any) => item.id === finding.clause_id);
      expect(finding.metadata.match_start).toBeGreaterThanOrEqual(clause.text.indexOf(scenario.unilateral));
    }
    if (scenario.id === "mixed-risk") {
      const payment = report.findings.find((item: any) => item.evidence.rule_id === "R-PATTERN-PAYMENT-CYCLE");
      const penalty = report.findings.find((item: any) => item.evidence.rule_id === "R-PATTERN-PENALTY-RATE-TOTAL");
      expect(penalty.risk_level).toBe("high");
      expect(payment.evidence.quote).toContain("１２０");
      const card = page.locator(".findings-pane .finding-card").filter({ hasText: "付款周期过长" });
      await card.locator(".finding-summary").click();
      await expect(card.locator("blockquote")).toContainText("１２０");
      await expect(page.locator(".document-pane .active-clause")).toContainText("１２０");
      await watermark(page);
      await page.screenshot({ path: testInfo.outputPath("风险定位.png"), fullPage: true });
      await card.getByRole("button", { name: "确认", exact: true }).click();
      await expect(card.locator(".status-chip.confirmed")).toBeVisible();
      // Chromium accepts Secure cookies on loopback HTTP; use its own fetch.
      const persisted = await page.evaluate(async (url) => {
        const response = await fetch(url, { credentials: "include" });
        return { status: response.status, report: response.ok ? await response.json() : null };
      }, `${apiBase}/report/${report.report_id}`);
      expect(persisted.status).toBe(200);
      const saved = persisted.report;
      expect(saved.findings.find((item: any) => item.id === payment.id).review_status).toBe("confirmed");
      await writeFile(testInfo.outputPath("人工操作模拟后报告.json"), JSON.stringify(saved, null, 2), "utf8");
      for (const [button, suffix] of [["导出 Markdown", "md"], ["导出报告 DOCX", "docx"], ["下载 PDF", "pdf"]]) {
        const [download] = await Promise.all([
          page.waitForEvent("download"), page.getByRole("button", { name: button, exact: true }).click(),
        ]);
        expect(download.suggestedFilename()).toMatch(new RegExp(`\\.${suffix}$`));
        await download.saveAs(testInfo.outputPath(`报告.${suffix}`));
      }
      await page.getByRole("button", { name: "报告归档", exact: true }).click();
      await expect(page.locator(".archive-card").filter({ hasText: filename })).toBeVisible();
      await page.getByRole("button", { name: "系统设置", exact: true }).click();
      await page.getByRole("button", { name: "退出登录", exact: true }).click();
      const logoutStatus = await page.evaluate(async (url) => (
        await fetch(url, { credentials: "include" })
      ).status, `${apiBase}/report/${report.report_id}`);
      expect(logoutStatus).toBe(401);
    }
    await watermark(page);
    await page.screenshot({ path: testInfo.outputPath("测试结果.png"), fullPage: true });
    await writeFile(testInfo.outputPath("报告.json"), JSON.stringify(report, null, 2), "utf8");
    expect(errors).toEqual([]);
  });
}

test("用户模拟：手机端异步审查与四个 Agent 状态恢复", async ({ page }, testInfo) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page);
  await page.getByRole("button", { name: "合同与任务", exact: true }).click();
  await page.getByLabel("合同文件", { exact: true }).setInputFiles({
    name: "SYNTHETIC-mobile-worker.txt", mimeType: "text/plain",
    buffer: Buffer.from(contract(cases[0].body), "utf8"),
  });
  await page.getByRole("combobox", { name: /审查视角/ }).selectOption("neutral");
  await page.getByRole("button", { name: "上传并开始审查", exact: true }).click();
  await expect(page).toHaveURL(/#\/contracts\/[^/]+$/);
  await page.reload();
  const panel = page.getByRole("region", { name: "Agent 执行状态" });
  await expect(panel.locator(".agent-step.completed")).toHaveCount(4, { timeout: 90_000 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
  await watermark(page);
  await page.screenshot({ path: testInfo.outputPath("手机端四个Agent.png"), fullPage: true });
  await panel.getByRole("button", { name: "打开审查报告", exact: true }).click();
  await expect(page.locator(".summary-band")).toBeVisible();
  await expect(page.locator(".findings-pane .finding-card").filter({ hasText: "付款周期过长" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
  await watermark(page);
  await page.screenshot({ path: testInfo.outputPath("手机端风险报告.png"), fullPage: true });
  expect(errors).toEqual([]);
});

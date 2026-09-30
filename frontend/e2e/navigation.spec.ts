import { expect, test, type Page } from "@playwright/test";

const runtimeErrors = new WeakMap<Page, string[]>();
const apiRequests = new WeakMap<Page, string[]>();

const evaluationSummary = {
  cases: 0,
  passed: 0,
  failed: 0,
  average_recall: 0,
  missed: 0,
  violations: 0,
  unexpected: 0,
  results: [],
  trend: [],
};

const feedbackSummary = {
  reports: 0,
  findings: 0,
  pending: 0,
  confirmed: 0,
  dismissed: 0,
  resolved: 0,
  span_findings: 0,
  span_confirmed: 0,
  span_dismissed: 0,
  span_average_confidence: 0,
  rule_total: 0,
  rule_pending: 0,
  rule_confirmed: 0,
  rule_dismissed: 0,
};

const iterationRuns = Array.from({ length: 80 }, (_, index) => ({
  iteration_id: `iter-layout-${index}`,
  candidate_id: index === 0
    ? "cand-layout-with-an-extremely-long-candidate-identifier-that-must-not-expand-the-page"
    : `cand-layout-${index}`,
  mode: "manual",
  status: index === 0 ? "failed" : "evaluated",
  baseline_revision: 200 - index,
  policy: {},
  result: index === 0 ? { error_code: "iteration_evaluation_failed" } : {},
  created_at: "2026-07-16T00:00:00Z",
  updated_at: "2026-07-16T00:00:00Z",
}));

const iterationDetail = {
  ...iterationRuns[0],
  events: [{
    id: 1,
    event_type: "iteration.failed",
    detail: { diagnostic: "x".repeat(600) },
    created_at: "2026-07-16T00:00:00Z",
  }],
};

const openCandidate = {
  candidate_id: "cand-reject-layout",
  rule_id: "R-PATTERN-PAYMENT-CYCLE",
  title: "付款周期候选",
  action: "narrow",
  priority: "medium",
  recommendation: "收窄误报范围",
  examples: ["甲方应在验收合格后一百二十日内付款。"],
  example_fingerprints: [],
  source_refs: [],
  status: "open",
  source: "manual",
  created_at: "2026-07-16T00:00:00Z",
};

const adminIdentity = {
  schema_version: 1,
  actor_id: "navigation-test",
  tenant_id: "test",
  credential_id: "navigation-test",
  auth_method: "test",
  local_development: false,
  roles: ["system_admin"],
  scopes: ["*"],
  capabilities: {
    contract_review: true,
    evaluation_read: true,
    evaluation_write: true,
    evaluation_verify: true,
    rules_read: true,
    rules_test: true,
    rules_break_glass: true,
    rules_version_write: true,
    iteration_evaluate: true,
    iteration_read: true,
    iteration_deploy: true,
    iteration_approve: true,
    iteration_rollback: true,
    iteration_delete: true,
    audit_read: true,
  },
};

const authIdentities = new WeakMap<Page, Record<string, unknown>>();

test.beforeEach(async ({ page }) => {
  const errors: string[] = [];
  const requests: string[] = [];
  runtimeErrors.set(page, errors);
  apiRequests.set(page, requests);
  authIdentities.set(page, adminIdentity);
  page.on("pageerror", (error) => errors.push(`pageerror: ${error.message}`));
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(`console: ${message.text()}`);
  });

  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api/, "");
    requests.push(path);
    if (path === "/iterations/iter-layout-0" && route.request().method() === "DELETE") {
      await route.fulfill({ status: 204 });
      return;
    }
    if (path === "/rules/test" && route.request().method() === "POST") {
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({ detail: "规则引擎暂不可用" }),
      });
      return;
    }
    if (path === "/review-jobs" && route.request().method() === "POST") {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          job_id: "job-logout-poll",
          status: "queued",
          filename: "contract.txt",
          use_span_extraction: false,
          review_perspective: "neutral",
          attempts: 0,
          max_attempts: 3,
        }),
      });
      return;
    }
    if (path === "/review-jobs/job-logout-poll" && route.request().method() === "GET") {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          job_id: "job-logout-poll",
          status: "queued",
          filename: "contract.txt",
          use_span_extraction: false,
          review_perspective: "neutral",
          attempts: 0,
          max_attempts: 3,
        }),
      });
      return;
    }
    if (path === "/auth/logout" && route.request().method() === "POST") {
      await route.fulfill({ contentType: "application/json", body: '{"ok":true}' });
      return;
    }
    if (path.startsWith("/iterations/")) {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(iterationDetail),
      });
      return;
    }
    if (path === `/feedback/rule-candidates/${openCandidate.candidate_id}/reject`) {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          candidate: { ...openCandidate, status: "rejected" },
          message: "规则候选已驳回",
        }),
      });
      return;
    }
    const responses: Record<string, unknown> = {
      "/tenant-status": {
        status: "ok",
        llm_enabled: false,
        auth_enabled: true,
        persistent_store: "test",
        iteration_auto_promote_enabled: false,
        rule_count: 40,
        rules_ready: true,
      },
      "/auth/me": authIdentities.get(page) ?? adminIdentity,
      "/security/policy": {
        auth_enabled: true,
        tenant_isolation: "test",
        data_redaction: "test",
        retention_policy: "test",
        audit_logging: "test",
        external_llm_processing: "deny",
      },
      "/reports": { items: [], next_cursor: null, has_more: false },
      "/contracts": { items: [], next_cursor: null, has_more: false },
      "/contract-types": [{ value: "all", label: "全部合同" }],
      "/rules": [],
      "/rules/versions": { items: [], next_cursor: null, has_more: false },
      "/rules/versions/latest-diff": {
        base_version_id: null,
        target_version_id: null,
        added: [],
        removed: [],
        modified: [],
        summary: { added: 0, removed: 0, modified: 0 },
      },
      "/evaluation/summary": evaluationSummary,
      "/evaluation/real-samples": { items: [], next_cursor: null, has_more: false },
      "/evaluation/real-samples/summary": evaluationSummary,
      "/feedback/summary": feedbackSummary,
      "/feedback/rule-improvements": [],
      // Keep returning the stale open record to verify that a successful reject
      // is removed from the local queue without waiting for a second read.
      "/feedback/rule-candidates": { items: [openCandidate], next_cursor: null, has_more: false },
      "/iterations": iterationRuns,
    };
    if (!(path in responses)) {
      errors.push(`unhandled API: ${route.request().method()} ${path}`);
      await route.fulfill({ status: 501, contentType: "application/json", body: '{"detail":"unhandled test API"}' });
      return;
    }
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify(responses[path]),
    });
  });
});

test.afterEach(async ({ page }) => {
  expect(runtimeErrors.get(page) ?? []).toEqual([]);
});

const detailRoutes = [
  ["/reports", "报告归档", "/reports"],
  ["/rules/library", "规则库管理", "/rules"],
  ["/rules/test", "测试文本", "/contract-types"],
  ["/rules/candidates", "规则候选队列", "/feedback/rule-candidates"],
  ["/rules/real-samples", "真实样本验证", "/evaluation/real-samples"],
  ["/rules/feedback", "人工反馈沉淀", "/feedback/summary"],
  ["/rules/coverage", "覆盖矩阵", "/feedback/rule-improvements"],
  ["/rules/evaluation", "评估仪表盘", "/evaluation/summary"],
  ["/iterations", "迭代控制台", "/iterations"],
  ["/settings", "系统设置", "/tenant-status"],
] as const;

test("workbench route renders the upload workflow", async ({ page }) => {
  await page.goto("/#/");

  await expect(page).toHaveURL(/\/#\/$/);
  await expect(page.locator(".app-shell")).toBeVisible();
  await expect(page.locator('input[type="file"]')).toBeAttached();
  await expect.poll(() => apiRequests.get(page)?.includes("/reports")).toBe(true);
});

test("rule test failures are visible instead of looking like zero matches", async ({ page }) => {
  await page.goto("/#/rules/test");
  await page.getByLabel("测试文本").fill("第一条 付款条款");
  await page.getByRole("button", { name: "测试规则", exact: true }).click();

  await expect(page.getByRole("alert")).toHaveText("规则引擎暂不可用");
  await expect(page.getByText("测试中...", { exact: true })).toHaveCount(0);
  const errors = runtimeErrors.get(page) ?? [];
  runtimeErrors.set(page, errors.filter((item) => !item.includes("status of 503")));
});

test("logout stops review job polling", async ({ page }) => {
  await page.goto("/#/");
  await page.locator('input[type="file"]').setInputFiles({
    name: "contract.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("第一条 付款。"),
  });
  await page.getByRole("button", { name: "后台任务", exact: true }).click();
  await expect.poll(() => apiRequests.get(page)?.filter((path) => path === "/review-jobs/job-logout-poll").length ?? 0)
    .toBeGreaterThan(0);

  await page.goto("/#/settings");
  await page.getByRole("button", { name: "退出登录", exact: true }).click();
  const requestsAtLogout = apiRequests.get(page)?.filter((path) => path === "/review-jobs/job-logout-poll").length ?? 0;
  await page.waitForTimeout(2_200);
  const requestsAfterLogout = apiRequests.get(page)?.filter((path) => path === "/review-jobs/job-logout-poll").length ?? 0;

  expect(requestsAfterLogout).toBe(requestsAtLogout);
});

test("iteration console keeps dense history and long audit data within its layout", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/#/iterations");
  await expect(page.getByTestId("iteration-detail-card")).toBeVisible();

  const desktop = await page.evaluate(() => {
    const consolePanel = document.querySelector<HTMLElement>(".iterations-console")!;
    const listCard = document.querySelector<HTMLElement>("[data-testid='iteration-list-card']")!;
    const list = document.querySelector<HTMLElement>("[data-testid='iteration-list']")!;
    const detail = document.querySelector<HTMLElement>("[data-testid='iteration-detail-card']")!;
    return {
      consoleOverflow: consolePanel.scrollWidth - consolePanel.clientWidth,
      listScrollable: list.scrollHeight > list.clientHeight,
      listHeight: listCard.getBoundingClientRect().height,
      detailHeight: detail.getBoundingClientRect().height,
    };
  });
  expect(desktop.consoleOverflow).toBeLessThanOrEqual(1);
  expect(desktop.listScrollable).toBe(true);
  expect(desktop.detailHeight).toBeLessThan(desktop.listHeight);

  await page.setViewportSize({ width: 390, height: 844 });
  const mobile = await page.evaluate(() => {
    const consolePanel = document.querySelector<HTMLElement>(".iterations-console")!;
    const listCard = document.querySelector<HTMLElement>("[data-testid='iteration-list-card']")!;
    const detail = document.querySelector<HTMLElement>("[data-testid='iteration-detail-card']")!;
    return {
      consoleOverflow: consolePanel.scrollWidth - consolePanel.clientWidth,
      listTop: listCard.getBoundingClientRect().top,
      detailTop: detail.getBoundingClientRect().top,
    };
  });
  expect(mobile.consoleOverflow).toBeLessThanOrEqual(1);
  expect(mobile.detailTop).toBeGreaterThan(mobile.listTop);
});

test("an administrator can delete a terminal iteration record", async ({ page }) => {
  page.on("dialog", (dialog) => dialog.accept());
  await page.goto("/#/iterations");
  await expect(page.getByTestId("iteration-detail-card")).toBeVisible();
  await page.getByRole("button", { name: "删除运行记录", exact: true }).click();
  await expect(page.getByText("运行记录已删除", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /cand-layout-with-an-extremely-long/ })).toHaveCount(0);
});

test("rejected rule candidates disappear from the open queue immediately", async ({ page }) => {
  await page.goto("/#/rules/candidates");
  const card = page.locator(".candidate-card").filter({ hasText: openCandidate.candidate_id });
  await expect(card).toBeVisible();
  await card.getByRole("button", { name: "驳回", exact: true }).click();
  await expect(card).toHaveCount(0);
  await expect(page.getByText("暂无规则候选。请先在人工反馈沉淀中点击“转规则候选”。", { exact: true }))
    .toBeVisible();
});

test("evaluation verifier sees the sample list without the registration editor", async ({ page }) => {
  authIdentities.set(page, {
    ...adminIdentity,
    actor_id: "evaluation-checker-1",
    credential_id: "credential-evaluation-checker-1",
    roles: ["evaluation_curator", "rule_approver", "release_manager"],
    scopes: [
      "evaluation:read",
      "evaluation:verify",
      "rules:read",
      "rules:test",
      "iteration:read",
      "iteration:approve",
      "iteration:deploy",
      "iteration:rollback",
    ],
    capabilities: {
      ...adminIdentity.capabilities,
      contract_review: false,
      evaluation_write: false,
      rules_break_glass: false,
      rules_version_write: false,
      iteration_evaluate: false,
      iteration_delete: false,
      audit_read: false,
    },
  });

  await page.goto("/#/rules/real-samples");

  await expect(page.getByRole("heading", { name: "真实样本验证", exact: true })).toBeVisible();
  await expect(page.getByText("登记真实样本", { exact: true })).toHaveCount(0);
  await expect(page.getByPlaceholder("例如：技术服务合同 / 付款条款")).toHaveCount(0);
  await expect(page.getByText("暂无真实样本。", { exact: true })).toBeVisible();
  await expect(page.locator(".real-sample-grid")).toHaveClass(/read-only/);
});

for (const [path, title, expectedApi] of detailRoutes) {
  test(`${title} route renders its page and loads data`, async ({ page }) => {
    await page.goto(`/#${path}`);

    await expect(page).toHaveURL(new RegExp(`/#${path.replaceAll("/", "\\/")}$`));
    if (path.startsWith("/rules/")) {
      await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
    } else {
      await expect(page.locator(".detail-header h2")).toHaveText(title);
    }
    await expect(page.locator(".workspace")).toBeVisible();
    await expect.poll(() => apiRequests.get(page)?.includes(expectedApi)).toBe(true);
  });
}

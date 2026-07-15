import { expect, test } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.route("**/api/health", async (route) => {
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        status: "ok",
        llm_enabled: false,
        auth_enabled: true,
        persistent_store: "test",
        iteration_auto_promote_enabled: false,
        rule_count: 40,
        rules_ready: true,
      }),
    });
  });
  await page.route("**/api/auth/me", async (route) => {
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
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
          audit_read: true,
        },
      }),
    });
  });
  await page.route("**/api/security/policy", async (route) => {
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        auth_enabled: true,
        tenant_isolation: "test",
        data_redaction: "test",
        retention_policy: "test",
        audit_logging: "test",
        external_llm_processing: "deny",
      }),
    });
  });
  await page.route("**/api/reports", async (route) => {
    await route.fulfill({ contentType: "application/json", body: "[]" });
  });
});

const detailRoutes = [
  ["/reports", "报告归档"],
  ["/rules/library", "规则库管理"],
  ["/rules/test", "测试文本"],
  ["/rules/candidates", "规则候选队列"],
  ["/rules/real-samples", "真实样本验证"],
  ["/rules/feedback", "人工反馈沉淀"],
  ["/rules/coverage", "覆盖矩阵"],
  ["/rules/evaluation", "评估仪表盘"],
  ["/iterations", "迭代控制台"],
  ["/settings", "系统设置"],
] as const;

test("workbench route renders the upload workflow", async ({ page }) => {
  await page.goto("/#/");

  await expect(page).toHaveURL(/\/#\/$/);
  await expect(page.locator(".app-shell")).toBeVisible();
  await expect(page.locator('input[type="file"]')).toBeAttached();
});

for (const [path, title] of detailRoutes) {
  test(`${title} route renders its page`, async ({ page }) => {
    await page.goto(`/#${path}`);

    await expect(page).toHaveURL(new RegExp(`/#${path.replaceAll("/", "\\/")}$`));
    if (path.startsWith("/rules/")) {
      await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
    } else {
      await expect(page.locator(".detail-header h2")).toHaveText(title);
    }
    await expect(page.locator(".workspace")).toBeVisible();
  });
}

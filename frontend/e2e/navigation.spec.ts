import { expect, test } from "@playwright/test";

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

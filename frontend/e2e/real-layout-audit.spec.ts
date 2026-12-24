import { expect, test, type Page } from "@playwright/test";

const frontendUrl = process.env.USER_SIM_FRONTEND_URL ?? "http://127.0.0.1:4173";
const apiBase = process.env.USER_SIM_API_BASE ?? "http://127.0.0.1:18081";
const username = process.env.USER_SIM_ADMIN_USERNAME ?? "local-admin";
const password = process.env.USER_SIM_ADMIN_PASSWORD ?? "";

const routes = [
  ["/workbench", "审查工作台"],
  ["/contracts", "合同与任务"],
  ["/reports", "报告归档"],
  ["/governance/library", "规则库管理"],
  ["/governance/test", "测试沙盒"],
  ["/governance/candidates", "候选队列"],
  ["/governance/real-samples", "真实样本"],
  ["/governance/feedback", "人工反馈"],
  ["/governance/coverage", "覆盖矩阵"],
  ["/governance/evaluation", "评估仪表盘"],
  ["/iterations", "迭代控制台"],
  ["/settings", "系统设置"],
] as const;

const viewports = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "compact", width: 1024, height: 768 },
  { name: "mobile", width: 390, height: 844 },
] as const;

async function login(page: Page) {
  await page.goto(`${frontendUrl}/login`);
  await page.getByText("高级设置：后端 API 地址").click();
  await page.getByPlaceholder("/api").fill(apiBase);
  await page.getByPlaceholder(/请输入用户名/).fill(username);
  await page.getByPlaceholder("请输入密码").fill(password);
  const [response] = await Promise.all([
    page.waitForResponse((item) => item.url().endsWith("/auth/login")),
    page.getByRole("button", { name: "登录系统" }).click(),
  ]);
  expect(response.ok()).toBe(true);
  await expect(page).toHaveURL(/\/workbench$/);
}

test.describe("real frontend layout audit", () => {
  test("all navigation pages stay inside the viewport", async ({ page }) => {
    if (!password) {
      throw new Error("真实布局审计需要 USER_SIM_ADMIN_PASSWORD；请配置凭证后重试。");
    }
    test.setTimeout(180_000);
    const runtimeErrors: string[] = [];
    page.on("pageerror", (error) => runtimeErrors.push(error.message));
    await login(page);

    const failures: string[] = [];
    for (const viewport of viewports) {
      await page.setViewportSize(viewport);
      for (const [path, label] of routes) {
        await page.goto(`${frontendUrl}${path}`);
        await expect(page.locator(".app-content-area")).toBeVisible({ timeout: 15_000 });
        await page.waitForLoadState("networkidle");

        const audit = await page.evaluate(() => {
          const viewportWidth = document.documentElement.clientWidth;
          return {
            documentOverflow: document.documentElement.scrollWidth - viewportWidth,
          };
        });
        if (audit.documentOverflow > 1) {
          failures.push(`${viewport.name} ${label}: ${JSON.stringify(audit)}`);
        }
      }
    }

    expect(runtimeErrors).toEqual([]);
    expect(failures).toEqual([]);
  });
});

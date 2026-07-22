import { expect, test, type Page } from "@playwright/test";

const frontendUrl = process.env.USER_SIM_FRONTEND_URL ?? "http://127.0.0.1:4173";
const apiBase = process.env.USER_SIM_API_BASE ?? "http://127.0.0.1:18081";
const username = process.env.USER_SIM_ADMIN_USERNAME ?? "local-admin";
const password = process.env.USER_SIM_ADMIN_PASSWORD ?? "";

const routes = [
  ["/", "审查工作台"],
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

const viewports = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "compact", width: 1024, height: 768 },
  { name: "mobile", width: 390, height: 844 },
] as const;

async function login(page: Page) {
  await page.goto(`${frontendUrl}/#/settings`);
  await page.getByLabel("API 地址", { exact: true }).fill(apiBase);
  await page.getByRole("button", { name: "保存配置", exact: true }).click();
  await page.getByLabel("用户名", { exact: true }).fill(username);
  await page.getByLabel("密码", { exact: true }).fill(password);
  const [response] = await Promise.all([
    page.waitForResponse((item) => item.url().endsWith("/auth/login")),
    page.getByRole("button", { name: "登录", exact: true }).click(),
  ]);
  expect(response.ok()).toBe(true);
  await expect(page).toHaveURL(/\/#\/$/);
}

test.describe("real frontend layout audit", () => {
  test("all navigation pages stay inside the viewport", async ({ page }) => {
    if (!password) {
      throw new Error(
        "真实布局审计需要 USER_SIM_ADMIN_PASSWORD；请通过 CI 任务或显式配置凭证后重试。",
      );
    }
    test.setTimeout(180_000);
    const runtimeErrors: string[] = [];
    page.on("pageerror", (error) => runtimeErrors.push(error.message));
    await login(page);

    const failures: string[] = [];
    for (const viewport of viewports) {
      await page.setViewportSize(viewport);
      for (const [path, label] of routes) {
        await page.goto(`${frontendUrl}/#${path}`);
        await expect(page.locator(".workspace")).toBeVisible({ timeout: 15_000 });
        await page.waitForLoadState("networkidle");
        if (path === "/iterations") {
          await expect(page.locator("[data-testid='iteration-list-card']")).toBeVisible({
            timeout: 15_000,
          });
          const iterationList = page.getByTestId("iteration-list");
          if (await iterationList.count()) {
            await expect(iterationList).toBeVisible({ timeout: 15_000 });
          } else {
            await expect(
              page.getByText("暂无迭代记录。可先从规则候选队列发起后端迭代。", { exact: true }),
            ).toBeVisible({ timeout: 15_000 });
          }
        }

        const audit = await page.evaluate(() => {
          const viewportWidth = document.documentElement.clientWidth;
          const visible = Array.from(document.querySelectorAll<HTMLElement>("body *"))
            .filter((element) => {
              const style = getComputedStyle(element);
              const rect = element.getBoundingClientRect();
              return style.display !== "none"
                && style.visibility !== "hidden"
                && rect.width > 0
                && rect.height > 0;
            });
          const offenders = visible
            .map((element) => {
              const rect = element.getBoundingClientRect();
              return {
                tag: element.tagName.toLowerCase(),
                className: typeof element.className === "string" ? element.className : "",
                text: (element.textContent ?? "").trim().replace(/\s+/g, " ").slice(0, 80),
                left: Math.round(rect.left),
                right: Math.round(rect.right),
                width: Math.round(rect.width),
                insideScrollableNav: Boolean(element.closest(".product-nav")),
              };
            })
            .filter((item) => (
              !item.insideScrollableNav && (item.left < -1 || item.right > viewportWidth + 1)
            ))
            .slice(0, 8);
          const workspace = document.querySelector<HTMLElement>(".workspace");
          const nav = document.querySelector<HTMLElement>(".product-nav");
          const activeNavItem = nav?.querySelector<HTMLElement>(".nav-item.active");
          const navRect = nav?.getBoundingClientRect();
          const activeNavRect = activeNavItem?.getBoundingClientRect();
          return {
            documentOverflow: document.documentElement.scrollWidth - viewportWidth,
            workspaceOverflow: workspace ? workspace.scrollWidth - workspace.clientWidth : 0,
            workspaceTop: workspace ? Math.round(workspace.getBoundingClientRect().top) : 0,
            activeNavVisible: !navRect || !activeNavRect || (
              activeNavRect.left >= navRect.left - 1 && activeNavRect.right <= navRect.right + 1
            ),
            offenders,
          };
        });
        const workspaceBelowFold = viewport.width <= 1220 && audit.workspaceTop > viewport.height * 0.5;
        if (
          audit.documentOverflow > 1
          || audit.workspaceOverflow > 1
          || audit.offenders.length
          || workspaceBelowFold
          || !audit.activeNavVisible
        ) {
          failures.push(`${viewport.name} ${label}: ${JSON.stringify(audit)}`);
        }
      }
    }

    expect(runtimeErrors).toEqual([]);
    expect(failures).toEqual([]);
  });
});

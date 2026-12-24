import { expect, test, type Page } from "@playwright/test";
import { createVisualApiState, installVisualApi } from "./support/visual";

async function collectErrors(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(`console: ${m.text()}`);
  });
  return errors;
}

test("unauthenticated visitors redirect to /login and login restores target URL", async ({ page }) => {
  const errors = await collectErrors(page);
  let loggedIn = false;
  const state = createVisualApiState();

  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api/, "");
    if (path === "/tenant-status") {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify(state.health) });
      return;
    }
    if (path === "/security/policy") {
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ auth_enabled: true, tenant_isolation: "row_level", external_llm_processing: "deny" }),
      });
      return;
    }
    if (path === "/auth/me") {
      if (!loggedIn) {
        await route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ detail: "未登录" }) });
      } else {
        await route.fulfill({ contentType: "application/json", body: JSON.stringify(state.identity) });
      }
      return;
    }
    if (path === "/auth/login" && route.request().method() === "POST") {
      loggedIn = true;
      await route.fulfill({ contentType: "application/json", body: JSON.stringify(state.identity) });
      return;
    }
    if (path === "/auth/logout" && route.request().method() === "POST") {
      loggedIn = false;
      await route.fulfill({ contentType: "application/json", body: JSON.stringify({ ok: true }) });
      return;
    }
    if (path === "/reports") {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify({ items: [], next_cursor: null, has_more: false }) });
      return;
    }
    await route.fulfill({ contentType: "application/json", body: "{}" });
  });

  await page.goto("/reports");
  await expect(page).toHaveURL(/\/login\?redirect=(%2F|\/)reports/);

  await page.getByPlaceholder(/请输入用户名/).fill("contract-maker-1");
  await page.getByPlaceholder("请输入密码").fill("secret-pass");
  await page.getByRole("button", { name: "登录系统" }).click();

  await expect(page).toHaveURL(/\/reports$/);
  await expect(page.getByText("历史审查报告归档")).toBeVisible();

  // Toggle dark theme & verify html attribute
  await page.getByTestId("theme-toggle-btn").click();
  await expect(page.locator("html")).toHaveAttribute("theme-mode", "dark");
  await page.getByTestId("theme-toggle-btn").click();
  await expect(page.locator("html")).not.toHaveAttribute("theme-mode", "dark");

  // Logout redirects back to /login
  await page.locator(".user-menu-btn").click();
  await page.getByText("退出登录").click();
  await expect(page).toHaveURL(/\/login$/);
  expect(errors.filter((e) => !e.includes("401 (Unauthorized)"))).toEqual([]);
});

test("RBAC hides unauthorized nav links and blocks restricted routes", async ({ page }) => {
  const errors = await collectErrors(page);
  const state = createVisualApiState();
  state.identity = {
    ...state.identity,
    actor_id: "evaluation-checker-1",
    roles: ["evaluation_curator"],
    capabilities: {
      ...state.identity.capabilities,
      contract_review: false,
      rules_read: false,
      rules_test: false,
      evaluation_read: true,
      evaluation_verify: true,
      iteration_read: true,
    },
  };
  await installVisualApi(page, state);

  await page.goto("/workbench");
  await expect(page).toHaveURL(/\/governance\/candidates$/);

  await expect(page.locator(".app-sidebar-menu")).not.toContainText("审查工作台");
  await expect(page.locator(".app-sidebar-menu")).not.toContainText("报告归档");
  await expect(page.locator(".app-sidebar-menu")).toContainText("规则治理中心");
  await expect(page.locator(".app-sidebar-menu")).toContainText("迭代控制台");
  expect(errors).toEqual([]);
});

test("all primary routes stay within viewport on desktop and mobile", async ({ page }) => {
  const errors = await collectErrors(page);
  await installVisualApi(page);

  for (const path of ["/workbench", "/contracts", "/reports", "/governance/library", "/iterations", "/settings"]) {
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 844 });
      await page.goto(path);
      await page.locator(".app-shell-layout").waitFor();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow, `${path} overflow at ${width}px`).toBeLessThanOrEqual(1);
    }
  }
  expect(errors).toEqual([]);
});

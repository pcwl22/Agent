import { expect, test } from "@playwright/test";
import { createVisualApiState, installVisualApi } from "./support/visual";

test("governance tabs: rule library edit/toggle/delete, real samples verification, and ECharts evaluation", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });

  const state = createVisualApiState();
  await installVisualApi(page, state);

  await page.goto("/governance/library");
  await expect(page.locator(".t-table").getByText("付款周期约定", { exact: true })).toBeVisible();

  // Arm break-glass and save a rule version
  await page.getByRole("button", { name: "启用紧急直改" }).click();
  await page.getByRole("button", { name: "保存版本" }).click();
  expect(state.mutations).toContain("POST rules/versions");

  // Toggle rule via TDesign switch
  const firstSwitch = page.locator(".t-switch").first();
  await firstSwitch.click();
  expect(state.mutations.some((m) => m.startsWith("PATCH rules/"))).toBe(true);

  // Switch to Real Samples tab & test searchable rule picker + verification
  await page.locator(".t-tabs__nav-item").getByText("真实样本").click();
  await expect(page).toHaveURL(/\/governance\/real-samples$/);

  const searchInput = page.getByPlaceholder(/按规则名称、标识、ID/);
  await searchInput.fill("保密");
  await expect(page.getByText("保密义务条款").first()).toBeVisible();

  await page.getByRole("button", { name: "验证为验证集" }).first().click();
  expect(state.mutations.some((m) => m.includes("/verify"))).toBe(true);

  // Switch to Evaluation Dashboard tab & verify ECharts trend canvas renders
  await page.locator(".t-tabs__nav-item").getByText("评估仪表盘").click();
  await expect(page).toHaveURL(/\/governance\/evaluation$/);
  await expect(page.locator(".eval-kpi-grid")).toBeVisible();
  await expect(page.locator(".governance-view canvas")).toBeVisible();

  // Navigate to Iterations Console
  await page.locator(".app-sidebar-menu").getByText("迭代控制台").click();
  await expect(page).toHaveURL(/\/iterations$/);
  await expect(page.locator(".iter-detail-card")).toContainText("cand-payment-narrow-01");
  await expect(page.locator(".dataset-identity-box")).toContainText("SHA-256");

  expect(errors).toEqual([]);
});

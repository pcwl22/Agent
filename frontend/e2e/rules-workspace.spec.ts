/*
 * Behavioural coverage for the rules library and real-sample sections.
 *
 * The visual spec only proves that the first paint is unchanged; these tests
 * pin the interactions that move into the extracted components so the
 * RulesModelPage split cannot silently drop an emit or a reload.
 */
import { expect, test, type Page } from "@playwright/test";

import {
  createVisualApiState,
  expectNoUnhandledApiRequests,
  installVisualApi,
  prepareVisualPage,
  waitForSettledPage,
} from "./support/visual";

async function openRulesPage(page: Page, path: string, ready: string) {
  const state = await installVisualApi(page);
  await prepareVisualPage(page);
  await page.goto(`/#${path}`);
  await waitForSettledPage(page, ready);
  return state;
}

/** Production rules are read-only until break-glass is armed. */
async function armBreakGlass(page: Page) {
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "启用紧急直改", exact: true }).click();
  await expect(page.locator(".rule-governance-banner.armed")).toBeVisible();
}

test("library saves a new rule version from the current runtime state", async ({ page }) => {
  const state = await openRulesPage(page, "/rules/library", ".rule-row");
  await expect(page.locator(".rule-editor-head strong").first()).toHaveText("付款周期约定");

  await page.getByRole("button", { name: "保存版本", exact: true }).click();

  await expect(page.getByText(/已保存最新规则版本：rv-2026-10-27-0/)).toBeVisible();
  await expect(page.locator(".rule-version-card")).toHaveCount(3);
  await expect.poll(() => state.mutations).toContain("POST rules/versions");
  expectNoUnhandledApiRequests(state);
});

test("library persists a rule toggle through PATCH and reflects it in the list", async ({ page }) => {
  const state = await openRulesPage(page, "/rules/library", ".rule-row");
  await expect(page.locator(".rule-row")).toHaveCount(3);
  await expect(page.locator(".rule-row.disabled")).toHaveCount(1);
  await armBreakGlass(page);

  await page.locator(".switch-line input").click();

  await expect.poll(() => state.mutations).toContain("PATCH rules/R-PAYMENT-CYCLE");
  await expect(page.locator(".rule-row.disabled")).toHaveCount(2);
  await expect(page.locator(".switch-line span")).toHaveText("已停用");
  expectNoUnhandledApiRequests(state);
});

test("library deletes a rule only after the inline confirmation", async ({ page }) => {
  const state = await openRulesPage(page, "/rules/library", ".rule-row");
  await armBreakGlass(page);

  await page.getByRole("button", { name: "删除规则", exact: true }).click();
  await page.getByRole("button", { name: "确认删除", exact: true }).click();

  await expect.poll(() => state.mutations).toContain("DELETE rules/R-PAYMENT-CYCLE");
  await expect(page.locator(".rule-row")).toHaveCount(2);
  await expect(page.locator(".rule-row").filter({ hasText: "付款周期约定" })).toHaveCount(0);
  expectNoUnhandledApiRequests(state);
});

test("real samples register a new sample and refresh the list", async ({ page }) => {
  const state = await openRulesPage(page, "/rules/real-samples", ".sample-result-card");
  await expect(page.locator(".sample-result-card")).toHaveCount(2);

  await page.getByLabel("样本名称").fill("租赁合同 / 押金条款");
  await page.getByLabel("合同文本").fill("出租方应在退租后三十日内退还押金。");
  await page.getByRole("button", { name: "登记样本", exact: true }).click();

  await expect.poll(() => state.mutations).toContain("POST evaluation/real-samples");
  await expect(page.locator(".sample-result-card")).toHaveCount(3);
  await expect(page.getByText("租赁合同 / 押金条款", { exact: true })).toBeVisible();
  expectNoUnhandledApiRequests(state);
});

test("real samples verifies a provisional label and updates its provenance", async ({ page }) => {
  const state = await openRulesPage(page, "/rules/real-samples", ".sample-result-card");
  const provisional = page
    .locator(".sample-result-card")
    .filter({ hasText: "采购合同 / 保密条款" });
  await expect(provisional).toContainText("隔离样本，不参与迭代门禁");

  await provisional.getByRole("button", { name: "验证为验证集", exact: true }).click();

  await expect.poll(() => state.mutations)
    .toContain("POST evaluation/real-samples/sample-confidentiality-002/verify");
  await expect(provisional).toContainText("标签与来源已验证，可纳入迭代门禁");
  expectNoUnhandledApiRequests(state);
});

test("read-only identity keeps the real-sample editor hidden", async ({ page }) => {
  const state = createVisualApiState();
  state.identity = {
    ...state.identity,
    capabilities: { ...state.identity.capabilities, evaluation_write: false },
  };
  await installVisualApi(page, state);
  await prepareVisualPage(page);
  await page.goto("/#/rules/real-samples");
  await waitForSettledPage(page, ".real-sample-grid");

  await expect(page.locator(".real-sample-grid")).toHaveClass(/read-only/);
  await expect(page.getByText("登记真实样本", { exact: true })).toHaveCount(0);
  await expect(page.getByLabel("样本名称")).toHaveCount(0);
  expectNoUnhandledApiRequests(state);
});

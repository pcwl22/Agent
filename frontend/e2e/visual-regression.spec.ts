/*
 * Visual regression baselines for the pages touched by the styles.css and
 * RulesModelPage.vue split.
 *
 * Baselines are platform-specific (fonts and sub-pixel rendering differ), so
 * the file only runs when it is requested explicitly:
 *
 *   npm run test:visual
 *
 * The default `npm run test:e2e` ignores it, which keeps CI on its current
 * cross-platform contract. Regenerate after an intentional UI change with:
 *
 *   npm run test:visual -- --update-snapshots
 */
import { expect, test, type Page } from "@playwright/test";

import {
  expectNoUnhandledApiRequests,
  installVisualApi,
  prepareVisualPage,
  waitForSettledPage,
} from "./support/visual";

interface RouteCase {
  name: string;
  path: string;
  ready: string;
  count?: number;
  text?: string;
}

const routes: RouteCase[] = [
  { name: "workbench", path: "/", ready: ".upload-page h2" },
  { name: "rules-library", path: "/rules/library", ready: ".rule-row", count: 3 },
  { name: "rules-candidates", path: "/rules/candidates", ready: ".candidate-card", count: 2 },
  { name: "rules-real-samples", path: "/rules/real-samples", ready: ".sample-result-card", count: 2 },
  {
    name: "iterations",
    path: "/iterations",
    ready: "[data-testid='iteration-detail-card'] .iteration-detail-head",
    text: "cand-payment-narrow-01",
  },
  { name: "settings", path: "/settings", ready: ".settings-hero", text: "服务连接正常" },
];

const viewports = [
  { label: "desktop", width: 1440, height: 900 },
  { label: "mobile", width: 390, height: 844 },
] as const;

test.describe.configure({ mode: "serial" });

for (const viewport of viewports) {
  test.describe(`${viewport.label} ${viewport.width}px`, () => {
    test.use({
      viewport: { width: viewport.width, height: viewport.height },
      locale: "zh-CN",
      timezoneId: "Asia/Shanghai",
    });

    for (const route of routes) {
      test(`${route.name} matches its screenshot baseline`, async ({ page }) => {
        const runtimeErrors = collectRuntimeErrors(page);
        const state = await installVisualApi(page);
        await prepareVisualPage(page);
        await page.goto(`/#${route.path}`);
        await waitForSettledPage(page, route.ready);

        if (route.count !== undefined) {
          await expect(page.locator(route.ready)).toHaveCount(route.count);
        }
        if (route.text) {
          await expect(page.getByText(route.text, { exact: true }).first()).toBeVisible();
        }

        expectNoUnhandledApiRequests(state);
        expect(runtimeErrors).toEqual([]);
        await expect(page).toHaveScreenshot(`${route.name}-${viewport.label}.png`, {
          fullPage: true,
        });
      });
    }
  });
}

function collectRuntimeErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  return errors;
}

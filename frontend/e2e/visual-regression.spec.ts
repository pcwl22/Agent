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
}

const routes: RouteCase[] = [
  { name: "workbench", path: "/workbench", ready: ".upload-main-card h2" },
  { name: "rules-library", path: "/governance/library", ready: ".t-table" },
  { name: "rules-candidates", path: "/governance/candidates", ready: ".candidates-grid" },
  { name: "rules-real-samples", path: "/governance/real-samples", ready: ".samples-list" },
  { name: "iterations", path: "/iterations", ready: ".iter-detail-card h3" },
  { name: "settings", path: "/settings", ready: ".settings-hero-card" },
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
        await page.goto(route.path);
        await waitForSettledPage(page, route.ready);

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

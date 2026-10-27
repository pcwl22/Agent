import { defineConfig, devices } from "@playwright/test";

const realUserSpecRequested = process.argv.some((argument) => (
  argument.includes("real-user-simulation.spec.ts")
  || argument.includes("real-layout-audit.spec.ts")
  || argument.includes("risk-user-simulation.spec.ts")
));
const runRealUserWorkflow = process.env.USER_SIM_ENABLED === "1" || realUserSpecRequested;
// Screenshot baselines are platform-specific; the default suite must stay
// portable, so the visual spec only runs when it is named explicitly.
const visualSpecRequested = process.argv.some((argument) => (
  argument.includes("visual-regression.spec.ts")
));
const runVisualRegression = process.env.VISUAL_REGRESSION === "1" || visualSpecRequested;
const testPort = Number(process.env.PLAYWRIGHT_PORT || "4173");
const testBaseUrl = `http://127.0.0.1:${testPort}`;

const ignoredRealUserSpecs = [
  "**/real-user-simulation.spec.ts",
  "**/real-layout-audit.spec.ts",
  "**/risk-user-simulation.spec.ts",
];

export default defineConfig({
  testDir: "./e2e",
  testIgnore: [
    ...(runRealUserWorkflow ? [] : ignoredRealUserSpecs),
    ...(runVisualRegression ? [] : ["**/visual-regression.spec.ts"]),
  ],
  fullyParallel: true,
  retries: process.env.CI ? 2 : 0,
  reporter: process.env.CI ? "github" : "list",
  expect: {
    toHaveScreenshot: {
      animations: "disabled",
      caret: "hide",
      maxDiffPixels: 0,
      threshold: 0.2,
      scale: "css",
    },
  },
  snapshotPathTemplate: "{testDir}/__screenshots__/{testFilePath}/{arg}-{platform}{ext}",
  use: {
    baseURL: testBaseUrl,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: {
    command: `npm run dev -- --host 127.0.0.1 --port ${testPort}`,
    url: testBaseUrl,
    reuseExistingServer: !process.env.CI,
  },
});

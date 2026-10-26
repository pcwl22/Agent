import { defineConfig, devices } from "@playwright/test";

const realUserSpecRequested = process.argv.some((argument) => (
  argument.includes("real-user-simulation.spec.ts")
  || argument.includes("real-layout-audit.spec.ts")
  || argument.includes("risk-user-simulation.spec.ts")
));
const runRealUserWorkflow = process.env.USER_SIM_ENABLED === "1" || realUserSpecRequested;
const testPort = Number(process.env.PLAYWRIGHT_PORT || "4173");
const testBaseUrl = `http://127.0.0.1:${testPort}`;

export default defineConfig({
  testDir: "./e2e",
  testIgnore: runRealUserWorkflow
    ? []
    : ["**/real-user-simulation.spec.ts", "**/real-layout-audit.spec.ts", "**/risk-user-simulation.spec.ts"],
  fullyParallel: true,
  retries: process.env.CI ? 2 : 0,
  reporter: process.env.CI ? "github" : "list",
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

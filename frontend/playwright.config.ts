import { defineConfig, devices } from "@playwright/test";

const realUserSpecRequested = process.argv.some((argument) => (
  argument.includes("real-user-simulation.spec.ts")
  || argument.includes("real-layout-audit.spec.ts")
));
const runRealUserWorkflow = process.env.USER_SIM_ENABLED === "1" || realUserSpecRequested;

export default defineConfig({
  testDir: "./e2e",
  testIgnore: runRealUserWorkflow
    ? []
    : ["**/real-user-simulation.spec.ts", "**/real-layout-audit.spec.ts"],
  fullyParallel: true,
  retries: process.env.CI ? 2 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: "http://127.0.0.1:4173",
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: {
    command: "npm run dev -- --host 127.0.0.1 --port 4173",
    url: "http://127.0.0.1:4173",
    reuseExistingServer: !process.env.CI,
  },
});

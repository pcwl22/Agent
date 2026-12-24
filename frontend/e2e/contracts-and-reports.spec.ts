import { expect, test } from "@playwright/test";
import { createVisualApiState, visualIdentity } from "./support/visual";

test("contracts task polling resumes on deep link and stops when leaving page", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  let phase = 0;
  let taskPolls = 0;
  const state = createVisualApiState();

  const contract = {
    contract_id: "c-100",
    filename: "采购服务合同.txt",
    contract_type: "采购合同",
    status: "reviewing",
    created_at: "2026-10-27T00:00:00Z",
    latest_task_id: "task-100",
    task_status: "running",
    report_id: null as string | null,
  };

  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api/, "");

    if (path === "/tenant-status") return route.fulfill({ contentType: "application/json", body: JSON.stringify(state.health) });
    if (path === "/auth/me") return route.fulfill({ contentType: "application/json", body: JSON.stringify(visualIdentity) });
    if (path === "/security/policy") return route.fulfill({ contentType: "application/json", body: JSON.stringify({ auth_enabled: true }) });
    if (path === "/contracts") return route.fulfill({ contentType: "application/json", body: JSON.stringify({ items: [contract], has_more: false, next_cursor: null }) });
    if (path === "/reports") {
      return route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              report_id: "rep-arch-1",
              contract_name: "历史采购合同.txt",
              contract_type: "采购合同",
              created_at: "2026-10-27T01:00:00Z",
              total_findings: 3,
              high: 1,
              medium: 1,
              low: 1,
              info: 0,
            },
          ],
          has_more: false,
          next_cursor: null,
        }),
      });
    }
    if (path === "/tasks/task-100") {
      taskPolls += 1;
      return route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          task_id: "task-100",
          status: phase >= 4 ? "succeeded" : "running",
          current_agent: phase >= 4 ? null : "clause_agent",
          report_id: phase >= 4 ? "rep-arch-1" : null,
          agents: ["document_agent", "clause_agent", "risk_agent", "report_agent"].map((name, i) => ({
            name,
            status: i < phase ? "completed" : i === phase ? "running" : "waiting",
            duration_ms: i < phase ? 120 : null,
          })),
        }),
      });
    }
    return route.fulfill({ contentType: "application/json", body: "{}" });
  });

  await page.goto("/contracts/task-100");
  await expect(page.locator(".agent-exec-card")).toBeVisible();
  await expect(page.locator(".agent-step-box.status-running")).toContainText("文档解析");

  phase = 4;
  await page.getByRole("button", { name: "刷新进度" }).click();
  await expect(page.locator(".agent-step-box.status-completed")).toHaveCount(4);
  await expect(page.getByRole("button", { name: "打开审查报告" })).toBeVisible();

  // Navigate to reports archive and confirm task polling stopped
  await page.locator(".app-sidebar-menu").getByText("报告归档").click();
  await expect(page).toHaveURL(/\/reports$/);
  await expect(page.getByText("历史采购合同.txt")).toBeVisible();

  const pollsAtNav = taskPolls;
  await page.waitForTimeout(1_800);
  expect(taskPolls).toBe(pollsAtNav);
  expect(errors).toEqual([]);
});

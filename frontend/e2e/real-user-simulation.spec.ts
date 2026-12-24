import { expect, test, type Page } from "@playwright/test";

const makerUsername = process.env.USER_SIM_MAKER_USERNAME ?? "contract-maker-1";
const makerPassword = process.env.USER_SIM_MAKER_PASSWORD ?? "";
const checkerUsername = process.env.USER_SIM_CHECKER_USERNAME ?? "evaluation-checker-1";
const checkerPassword = process.env.USER_SIM_CHECKER_PASSWORD ?? "";
const adminUsername = process.env.USER_SIM_ADMIN_USERNAME ?? "local-admin";
const adminPassword = process.env.USER_SIM_ADMIN_PASSWORD ?? "";
const frontendUrl = process.env.USER_SIM_FRONTEND_URL ?? "http://127.0.0.1:4173";
const apiBase = process.env.USER_SIM_API_BASE ?? "http://127.0.0.1:18081";
const runContractReview =
  process.env.USER_SIM_RUN_REVIEW === "1" || process.env.USER_SIM_RUN_LLM === "1";

async function login(page: Page, username: string, password: string) {
  await page.goto(`${frontendUrl}/login`);
  await page.getByText("高级设置：后端 API 地址").click();
  await page.getByPlaceholder("/api").fill(apiBase);
  await page.getByPlaceholder(/请输入用户名/).fill(username);
  await page.getByPlaceholder("请输入密码").fill(password);
  const [loginResponse] = await Promise.all([
    page.waitForResponse(
      (response) => response.url().endsWith("/auth/login") && response.request().method() === "POST",
    ),
    page.getByRole("button", { name: "登录系统" }).click(),
  ]);
  expect(loginResponse.ok()).toBe(true);
  expect((await loginResponse.json()).actor_id).toBe(username);
  await page.locator(".app-shell-layout").waitFor({ timeout: 15_000 });
}

test.describe("real user simulation", () => {
  test("maker reviews a contract and checker verifies a governed sample", async ({ page, browser }) => {
    if (!makerPassword || !checkerPassword || !adminPassword) {
      throw new Error("真实用户流程需要 maker、checker 和 admin 三类测试凭证。");
    }
    test.setTimeout(runContractReview ? 600_000 : 120_000);
    const runtimeErrors: string[] = [];
    page.on("pageerror", (error) => runtimeErrors.push(error.message));

    await login(page, makerUsername, makerPassword);

    await page.locator(".app-sidebar-menu").getByText("迭代控制台").click();
    await expect(page).toHaveURL(/\/iterations$/);
    await expect(page.locator(".iter-detail-card")).toBeVisible({ timeout: 15_000 });

    if (runContractReview) {
      await page.locator(".app-sidebar-menu").getByText("审查工作台").click();
      await page.locator('input[type="file"]').setInputFiles({
        name: "用户模拟-技术服务合同.txt",
        mimeType: "text/plain",
        buffer: Buffer.from(
          [
            "技术服务合同",
            "第一条 甲方应在验收合格后一百二十日内向乙方支付全部服务费。",
            "第二条 因履行本合同产生的一切责任均由乙方承担，乙方承担无限责任。",
            "第三条 合同期满后自动续期一年，乙方不得提前解除合同。",
          ].join("\n"),
          "utf8",
        ),
      });
      await page.getByRole("radio", { name: "乙方" }).click();
      await page.getByRole("button", { name: "同步审查" }).click();

      await expect(page.locator(".workbench-toolbar-card")).toBeVisible({ timeout: 540_000 });
      const firstFinding = page.locator(".finding-card-item").first();
      await expect(firstFinding).toBeVisible();
      await firstFinding.getByRole("button", { name: "确认" }).click();

      await page.locator(".app-sidebar-menu").getByText("报告归档").click();
      await expect(page.getByText("用户模拟-技术服务合同.txt").first()).toBeVisible({ timeout: 15_000 });
    }

    const sampleName = `用户模拟-付款条款-${Date.now()}`;
    await page.goto(`${frontendUrl}/governance/real-samples`);
    await page.getByPlaceholder("例如：技术服务合同 / 付款条款").fill(sampleName);
    await page
      .getByPlaceholder("粘贴真实合同片段，后端会脱敏后保存")
      .fill("甲方应在验收合格后一百二十日内向乙方支付全部服务费。");
    await page.getByRole("radio", { name: "乙方" }).click();
    await page.getByPlaceholder(/按规则名称、标识、ID/).fill("付款周期过长");
    const expectedPanel = page.locator(".t-collapse-panel").filter({ hasText: "期望命中规则" });
    await expectedPanel.locator(".t-checkbox").first().click();
    await page.getByRole("button", { name: "登记样本" }).click();
    await expect(page.locator(".sample-item-card").filter({ hasText: sampleName })).toBeVisible({
      timeout: 15_000,
    });

    const checkerContext = await browser.newContext();
    const checkerPage = await checkerContext.newPage();
    await login(checkerPage, checkerUsername, checkerPassword);
    await checkerPage.goto(`${frontendUrl}/governance/real-samples`);
    const checkerCard = checkerPage.locator(".sample-item-card").filter({ hasText: sampleName });
    await expect(checkerCard).toBeVisible({ timeout: 15_000 });
    await checkerCard.getByRole("button", { name: "验证为验证集" }).click();
    await expect(checkerCard.getByText(/标签与来源已验证/)).toBeVisible({ timeout: 15_000 });
    await checkerContext.close();

    const adminContext = await browser.newContext();
    const adminPage = await adminContext.newPage();
    await login(adminPage, adminUsername, adminPassword);
    await adminPage.goto(`${frontendUrl}/governance/real-samples`);
    const adminCard = adminPage.locator(".sample-item-card").filter({ hasText: sampleName });
    await adminCard.getByRole("button", { name: "删除" }).click();
    await adminPage.locator(".t-popconfirm__confirm").click();
    await expect(adminCard).toHaveCount(0);
    await adminContext.close();

    expect(runtimeErrors).toEqual([]);
  });
});

import { expect, test } from "@playwright/test";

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

async function login(page: import("@playwright/test").Page, username: string, password: string) {
  await page.goto(`${frontendUrl}/#/settings`);
  await page.getByLabel("API 地址", { exact: true }).fill(apiBase);
  await page.getByRole("button", { name: "保存配置", exact: true }).click();
  await page.getByLabel("用户名", { exact: true }).fill(username);
  await page.getByLabel("密码", { exact: true }).fill(password);
  const [loginResponse] = await Promise.all([
    page.waitForResponse((response) => (
      response.url().endsWith("/auth/login") && response.request().method() === "POST"
    )),
    page.getByRole("button", { name: "登录", exact: true }).click(),
  ]);
  expect(loginResponse.ok()).toBe(true);
  expect((await loginResponse.json()).actor_id).toBe(username);
  await expect(page).toHaveURL(/\/#\/$/);
  await page.getByRole("button", { name: "系统设置", exact: true }).click();
  await expect(page.getByText(username, { exact: true })).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "检测连接", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: /服务连接正常|规则服务未就绪/ }),
  ).toBeVisible({ timeout: 15_000 });
}

test.describe("real user simulation", () => {
  test("maker reviews a contract and checker verifies a governed sample", async ({ page, browser }) => {
    if (!makerPassword || !checkerPassword || !adminPassword) {
      throw new Error(
        "真实用户流程需要 maker、checker 和 admin 三类测试凭证；"
          + "请通过 CI 任务或显式配置凭证后重试。",
      );
    }
    test.setTimeout(runContractReview ? 600_000 : 120_000);
    const runtimeErrors: string[] = [];
    page.on("pageerror", (error) => runtimeErrors.push(error.message));

    await login(page, makerUsername, makerPassword);

    await page.getByRole("button", { name: "迭代控制台", exact: true }).click();
    await expect(page.locator(".iteration-list-card")).toBeVisible({ timeout: 15_000 });
    await expect(page.locator(".iteration-detail-card")).toBeVisible({ timeout: 15_000 });
    const iterationList = page.getByTestId("iteration-list");
    const hasIterationRuns = await iterationList.count() > 0;
    if (!hasIterationRuns) {
      await expect(page.getByText("暂无迭代记录。可先从规则候选队列发起后端迭代。", { exact: true })).toBeVisible();
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    const desktopIterationLayout = await page.evaluate(() => {
      const consolePanel = document.querySelector<HTMLElement>(".iterations-console")!;
      const listCard = document.querySelector<HTMLElement>("[data-testid='iteration-list-card']")!;
      const list = document.querySelector<HTMLElement>("[data-testid='iteration-list']")!;
      const detail = document.querySelector<HTMLElement>("[data-testid='iteration-detail-card']")!;
      return {
        overflow: consolePanel.scrollWidth - consolePanel.clientWidth,
        listScrollable: list ? list.scrollHeight > list.clientHeight : false,
        hasIterationRuns: Boolean(list),
        listHeight: listCard.getBoundingClientRect().height,
        detailHeight: detail.getBoundingClientRect().height,
      };
    });
    expect(desktopIterationLayout.overflow).toBeLessThanOrEqual(1);
    if (desktopIterationLayout.hasIterationRuns) {
      expect(desktopIterationLayout.listScrollable).toBe(true);
    }
    expect(desktopIterationLayout.detailHeight).toBeLessThanOrEqual(desktopIterationLayout.listHeight);

    await page.setViewportSize({ width: 390, height: 844 });
    const mobileIterationOverflow = await page.evaluate(() => {
      const consolePanel = document.querySelector<HTMLElement>(".iterations-console")!;
      return consolePanel.scrollWidth - consolePanel.clientWidth;
    });
    expect(mobileIterationOverflow).toBeLessThanOrEqual(1);
    await page.setViewportSize({ width: 1280, height: 720 });

    if (runContractReview) {
      await page.getByRole("button", { name: "审查工作台", exact: true }).click();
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
      await page.getByRole("radio", { name: "乙方", exact: true }).click();
      await expect(page.getByRole("radio", { name: "乙方", exact: true })).toHaveAttribute(
        "aria-checked",
        "true",
      );
      await page.getByRole("button", { name: "同步审查", exact: true }).click();

      await expect(page.locator(".summary-band")).toBeVisible({ timeout: 540_000 });
      const findingCards = page.locator(".findings-pane .finding-card");
      await expect(findingCards).not.toHaveCount(0);
      const firstFinding = findingCards.first();
      await firstFinding.locator(".finding-summary").click();
      await firstFinding.getByRole("button", { name: "确认", exact: true }).click();
      await expect(firstFinding.locator(".status-chip.confirmed")).toBeVisible({ timeout: 15_000 });

      await page.getByRole("button", { name: "报告归档", exact: true }).click();
      await expect(
        page.locator(".archive-card").filter({ hasText: "用户模拟-技术服务合同.txt" }),
      ).not.toHaveCount(0, { timeout: 15_000 });
      await page.getByRole("button", { name: "人工反馈沉淀", exact: true }).click();
      await page.getByRole("button", { name: "刷新", exact: true }).click();
      await expect(page.locator(".evaluation-grid")).toBeVisible({ timeout: 15_000 });
      await page.getByRole("button", { name: "规则库管理", exact: true }).click();
      await expect(page.locator(".rule-row").first()).toBeVisible({ timeout: 15_000 });
    }

    const sampleName = `用户模拟-付款条款-${Date.now()}`;
    await page.getByRole("button", { name: "真实样本验证", exact: true }).click();
    await page.getByLabel("样本名称", { exact: true }).fill(sampleName);
    await page
      .getByLabel("合同文本", { exact: true })
      .fill("甲方应在验收合格后一百二十日内向乙方支付全部服务费。");
    await page.getByRole("radio", { name: "乙方", exact: true }).click();
    await expect(page.getByRole("radio", { name: "乙方", exact: true })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    await page.getByPlaceholder("按规则名称、标识或依据搜索", { exact: true }).fill("付款周期过长");
    const expectedPanel = page.locator(".rule-pick-panel").filter({ hasText: "期望命中规则" });
    await expect(expectedPanel).toHaveAttribute("open", "");
    const expectedCheckbox = expectedPanel.locator('input[type="checkbox"]');
    await expect(expectedCheckbox).toHaveCount(1);
    await expectedPanel.locator(".rule-pick-item").click();
    await expect(expectedCheckbox).toBeChecked();
    await page.getByRole("button", { name: "登记样本", exact: true }).click();
    await expect(page.locator(".sample-result-card").filter({ hasText: sampleName })).toBeVisible({
      timeout: 15_000,
    });

    const checkerContext = await browser.newContext();
    const checkerPage = await checkerContext.newPage();
    const checkerRuntimeErrors: string[] = [];
    checkerPage.on("pageerror", (error) => checkerRuntimeErrors.push(error.message));
    await login(checkerPage, checkerUsername, checkerPassword);
    await checkerPage.getByRole("button", { name: "真实样本验证", exact: true }).click();
    const checkerSampleCard = checkerPage
      .locator(".sample-result-card")
      .filter({ hasText: sampleName });
    await expect(checkerSampleCard).toBeVisible({ timeout: 15_000 });
    await checkerSampleCard.getByRole("button", { name: "验证为验证集", exact: true }).click();
    await expect(checkerSampleCard.getByText("标签与来源已验证，可纳入迭代门禁", { exact: true })).toBeVisible({
      timeout: 15_000,
    });
    await checkerContext.close();

    await page.getByRole("button", { name: "刷新", exact: true }).click();
    const makerSampleCard = page.locator(".sample-result-card").filter({ hasText: sampleName });
    await expect(makerSampleCard).toBeVisible({ timeout: 15_000 });
    const [forbiddenDelete] = await Promise.all([
      page.waitForResponse((response) => (
        response.url().includes(`/evaluation/real-samples/`)
        && response.request().method() === "DELETE"
      )),
      (async () => {
        await makerSampleCard.getByRole("button", { name: "删除", exact: true }).click();
        await makerSampleCard.getByRole("button", { name: "确认删除", exact: true }).click();
      })(),
    ]);
    expect(forbiddenDelete.status()).toBe(403);
    await expect(makerSampleCard).toBeVisible();

    const adminContext = await browser.newContext();
    const adminPage = await adminContext.newPage();
    await login(adminPage, adminUsername, adminPassword);
    await adminPage.getByRole("button", { name: "真实样本验证", exact: true }).click();
    const adminSampleCard = adminPage.locator(".sample-result-card").filter({ hasText: sampleName });
    await expect(adminSampleCard).toBeVisible({ timeout: 15_000 });
    await adminSampleCard.getByRole("button", { name: "删除", exact: true }).click();
    await adminSampleCard.getByRole("button", { name: "确认删除", exact: true }).click();
    await expect(adminSampleCard).toHaveCount(0);
    await adminContext.close();
    await page.getByRole("button", { name: "刷新", exact: true }).click();
    await expect(page.locator(".sample-result-card").filter({ hasText: sampleName })).toHaveCount(0);
    expect(runtimeErrors).toEqual([]);
    expect(checkerRuntimeErrors).toEqual([]);
  });
});

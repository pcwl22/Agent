import { expect, test } from "@playwright/test";

const apiKey = process.env.USER_SIM_API_KEY ?? "";
const checkerApiKey = process.env.USER_SIM_CHECKER_API_KEY ?? "";
const frontendUrl = process.env.USER_SIM_FRONTEND_URL ?? "http://127.0.0.1:4173";
const apiBase = process.env.USER_SIM_API_BASE ?? "http://127.0.0.1:18083";
const runContractReview =
  process.env.USER_SIM_RUN_REVIEW === "1" || process.env.USER_SIM_RUN_LLM === "1";

test.describe("real user simulation", () => {
  test.skip(
    !apiKey || !checkerApiKey,
    "USER_SIM_API_KEY and USER_SIM_CHECKER_API_KEY are required for the real workflow",
  );

  test("maker reviews a contract and checker verifies a governed sample", async ({ page, browser }) => {
    test.setTimeout(runContractReview ? 600_000 : 120_000);

    await page.goto(`${frontendUrl}/#/settings`);
    await page.getByLabel("API 地址", { exact: true }).fill(apiBase);
    await page.getByLabel("API Key", { exact: true }).fill(apiKey);
    await page.getByRole("button", { name: "保存配置", exact: true }).click();
    await page.getByRole("button", { name: "检测连接", exact: true }).click();
    await expect(
      page.getByRole("heading", { name: /服务连接正常|规则服务未就绪/ }),
    ).toBeVisible({ timeout: 15_000 });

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
    await checkerPage.goto(`${frontendUrl}/#/settings`);
    await checkerPage.getByLabel("API 地址", { exact: true }).fill(apiBase);
    await checkerPage.getByLabel("API Key", { exact: true }).fill(checkerApiKey);
    await checkerPage.getByRole("button", { name: "保存配置", exact: true }).click();
    await checkerPage.getByRole("button", { name: "检测连接", exact: true }).click();
    await expect(
      checkerPage.getByRole("heading", { name: /服务连接正常|规则服务未就绪/ }),
    ).toBeVisible({ timeout: 15_000 });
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
    await makerSampleCard.getByRole("button", { name: "删除", exact: true }).click();
    await makerSampleCard.getByRole("button", { name: "确认删除", exact: true }).click();
    await expect(page.locator(".sample-result-card").filter({ hasText: sampleName })).toHaveCount(0);
  });
});

import { describe, expect, it, vi } from "vitest";

import { runMutationAndRefresh, runUiTask } from "./asyncTask";

describe("runUiTask", () => {
  it("captures rejected page initialization tasks and reports a visible message", async () => {
    const report = vi.fn();

    const succeeded = await runUiTask(
      async () => {
        throw new Error("规则服务不可用");
      },
      report,
      "加载失败",
    );

    expect(report).toHaveBeenCalledWith("规则服务不可用");
    expect(succeeded).toBe(false);
  });

  it("uses the fallback message for non-Error rejections", async () => {
    const report = vi.fn();

    const succeeded = await runUiTask(async () => Promise.reject("offline"), report, "加载失败");

    expect(report).toHaveBeenCalledWith("加载失败");
    expect(succeeded).toBe(false);
  });

  it("returns true after a successful task", async () => {
    await expect(runUiTask(async () => undefined, vi.fn(), "加载失败")).resolves.toBe(true);
  });
});

describe("runMutationAndRefresh", () => {
  it("reports a refresh failure after a successful mutation without rejecting", async () => {
    const mutate = vi.fn().mockResolvedValue(undefined);
    const onMutated = vi.fn();
    const refresh = vi.fn().mockRejectedValue(new Error("真实样本刷新失败"));
    const report = vi.fn();

    await expect(
      runMutationAndRefresh(mutate, onMutated, refresh, report, "保存真实样本失败"),
    ).resolves.toBeUndefined();

    expect(mutate).toHaveBeenCalledOnce();
    expect(onMutated).toHaveBeenCalledOnce();
    expect(refresh).toHaveBeenCalledOnce();
    expect(report).toHaveBeenCalledWith("真实样本刷新失败");
  });
});

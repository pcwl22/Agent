import { describe, expect, it } from "vitest";

import {
  canApproveIteration,
  canRollbackIteration,
  formatMetricDelta,
  iterationResultPresentation,
  iterationEventLabel,
  iterationModeLabel,
  iterationStatusMeta,
} from "./iterationPresentation";

describe("iteration presentation", () => {
  it("presents governed lifecycle states and allowed actions", () => {
    expect(iterationStatusMeta("awaiting_approval")).toEqual({ label: "等待审批", tone: "warning" });
    expect(iterationStatusMeta("promoted")).toEqual({ label: "已晋级", tone: "success" });
    expect(iterationStatusMeta("rolled_back")).toEqual({ label: "已回滚", tone: "neutral" });
    expect(canApproveIteration("awaiting_approval")).toBe(true);
    expect(canApproveIteration("evaluated")).toBe(false);
    expect(canRollbackIteration("promoted")).toBe(true);
  });

  it("makes modes, metric changes, and audit events readable", () => {
    expect(iterationModeLabel("shadow")).toBe("影子评估");
    expect(iterationModeLabel("auto")).toBe("受控自动");
    expect(formatMetricDelta(0.98, 1, { percent: true })).toBe("+2.00%");
    expect(formatMetricDelta(2, 0)).toBe("-2");
    expect(iterationEventLabel("iteration.awaiting_approval")).toBe("进入审批队列");
  });

  it("normalizes incomplete historical iteration results without throwing", () => {
    expect(iterationResultPresentation({
      quality_gate: { passed: true },
      evaluation_dataset_sha256: "test",
    })).toEqual({
      baseline: null,
      candidate: null,
      qualityGate: { passed: true, policy: {}, gates: [] },
      datasetIdentity: null,
      evaluationDatasetSha256: "test",
      errorMessage: "",
      complete: false,
    });
  });

  it("explains failed evaluations using stable backend error codes", () => {
    expect(iterationResultPresentation({
      error_code: "iteration_evaluation_failed",
    }).errorMessage).toBe("隔离评估执行失败，请检查候选规则、真实样本标签和后端日志后重新发起迭代。");
  });
});

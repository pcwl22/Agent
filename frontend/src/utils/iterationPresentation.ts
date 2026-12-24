import type {
  IterationDatasetIdentity,
  IterationMetrics,
  IterationMode,
  IterationQualityResult,
  IterationRun,
  IterationStatus,
} from "@/types";

export type IterationTagTheme = "default" | "primary" | "warning" | "success" | "danger";

const STATUS_META: Record<IterationStatus, { label: string; theme: IterationTagTheme }> = {
  pending: { label: "等待执行", theme: "default" },
  evaluating: { label: "评估中", theme: "primary" },
  evaluated: { label: "影子评估完成", theme: "primary" },
  awaiting_approval: { label: "等待审批", theme: "warning" },
  blocked: { label: "门禁阻断", theme: "danger" },
  promoted: { label: "已晋级", theme: "success" },
  rolled_back: { label: "已回滚", theme: "default" },
  failed: { label: "执行失败", theme: "danger" },
};

const EVENT_LABELS: Record<string, string> = {
  "iteration.created": "创建迭代",
  "iteration.evaluating": "开始隔离评估",
  "iteration.evaluated": "完成影子评估",
  "iteration.awaiting_approval": "进入审批队列",
  "iteration.blocked": "质量门禁阻断",
  "iteration.promoted": "规则已晋级",
  "iteration.rolled_back": "规则已回滚",
  "iteration.failed": "迭代执行失败",
};

const ERROR_MESSAGES: Record<string, string> = {
  iteration_evaluation_failed: "隔离评估执行失败，请检查候选规则、真实样本标签和后端日志后重新发起迭代。",
};

export interface IterationResultPresentation {
  baseline: IterationMetrics | null;
  candidate: IterationMetrics | null;
  qualityGate: Required<IterationQualityResult> | null;
  datasetIdentity: IterationDatasetIdentity | null;
  evaluationDatasetSha256: string;
  errorMessage: string;
  complete: boolean;
}

export function iterationResultPresentation(
  result: IterationRun["result"] | null | undefined,
): IterationResultPresentation {
  const qualityGate = result?.quality_gate
    ? {
        passed: result.quality_gate.passed === true,
        policy: result.quality_gate.policy ?? {},
        gates: Array.isArray(result.quality_gate.gates) ? result.quality_gate.gates : [],
      }
    : null;
  const baseline = result?.baseline ?? null;
  const candidate = result?.candidate ?? null;
  const datasetIdentity = result?.dataset_identity ?? null;
  const errorCode = result?.error_code?.trim() ?? "";
  return {
    baseline,
    candidate,
    qualityGate,
    datasetIdentity,
    evaluationDatasetSha256: result?.evaluation_dataset_sha256?.trim() ?? "",
    errorMessage: errorCode ? ERROR_MESSAGES[errorCode] ?? `迭代失败：${errorCode}` : "",
    complete: Boolean(baseline && candidate && qualityGate && datasetIdentity),
  };
}

export function iterationStatusMeta(status: IterationStatus) {
  return STATUS_META[status] ?? { label: status, theme: "default" as const };
}

export function iterationModeLabel(mode: IterationMode): string {
  return { shadow: "影子评估", manual: "人工审批", auto: "受控自动" }[mode];
}

export function iterationEventLabel(eventType: string): string {
  return EVENT_LABELS[eventType] ?? eventType;
}

export function canApproveIteration(status: IterationStatus): boolean {
  return status === "awaiting_approval";
}

export function canRollbackIteration(status: IterationStatus): boolean {
  return status === "promoted";
}

export function formatMetricDelta(
  baseline: number,
  candidate: number,
  options: { percent?: boolean } = {},
): string {
  const delta = candidate - baseline;
  const value = options.percent ? `${Math.abs(delta * 100).toFixed(2)}%` : String(Math.abs(delta));
  if (delta === 0) return options.percent ? "0.00%" : "0";
  return `${delta > 0 ? "+" : "-"}${value}`;
}

export function gateLabel(name: string): string {
  return (
    {
      minimum_cases: "最小用例数",
      average_recall_drop: "召回下降",
      failed_increase: "失败用例增加",
      missed_increase: "漏报增加",
      violations_increase: "违规命中增加",
      unexpected_increase: "意外命中增加",
    }[name] ?? name
  );
}

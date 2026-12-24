import { computed, ref } from "vue";
import { defineStore } from "pinia";
import type { IterationMetrics, IterationRun } from "@/types";
import { datasetExclusionLabel, datasetIdentityPresentation } from "@/utils/datasetPresentation";
import { formatMetric } from "@/utils/format";
import {
  canApproveIteration,
  canRollbackIteration,
  formatMetricDelta,
  iterationResultPresentation,
} from "@/utils/iterationPresentation";
import { useAuthStore } from "./auth";

export const useIterationsStore = defineStore("iterations", () => {
  const auth = useAuthStore();

  const runs = ref<IterationRun[]>([]);
  const selectedId = ref<string | null>(null);
  const selected = ref<IterationRun | null>(null);
  const loading = ref(false);
  const acting = ref(false);
  const error = ref("");
  const message = ref("");

  const resultPresentation = computed(() => iterationResultPresentation(selected.value?.result));
  const baseline = computed(() => resultPresentation.value.baseline);
  const candidate = computed(() => resultPresentation.value.candidate);
  const qualityGate = computed(() => resultPresentation.value.qualityGate);
  const datasetIdentity = computed(() => resultPresentation.value.datasetIdentity);
  const datasetPresentation = computed(() => datasetIdentityPresentation(datasetIdentity.value));

  const canApproveSelected = computed(
    () =>
      auth.capabilities?.iteration_approve === true &&
      !!selected.value &&
      canApproveIteration(selected.value.status),
  );
  const canRollbackSelected = computed(
    () =>
      auth.capabilities?.iteration_rollback === true &&
      !!selected.value &&
      canRollbackIteration(selected.value.status),
  );
  const canDeleteSelected = computed(
    () =>
      auth.capabilities?.iteration_delete === true &&
      !!selected.value &&
      !["pending", "evaluating"].includes(selected.value.status),
  );

  const datasetExclusions = computed(() =>
    Object.entries(datasetIdentity.value?.excluded_by_reason ?? {})
      .map(([code, count]) => ({ code, count, label: datasetExclusionLabel(code) }))
      .sort((a, b) => b.count - a.count || a.code.localeCompare(b.code)),
  );

  const metricRows = computed(() => {
    if (!baseline.value || !candidate.value) return [];
    const rows: Array<{ key: keyof IterationMetrics; label: string; percent?: boolean }> = [
      { key: "average_recall", label: "平均召回", percent: true },
      { key: "cases", label: "评估用例" },
      { key: "failed", label: "失败用例" },
      { key: "missed", label: "漏报" },
      { key: "violations", label: "违规命中" },
      { key: "unexpected", label: "意外命中" },
    ];
    return rows.map((row) => ({
      ...row,
      baseline: formatMetric(baseline.value![row.key], row.percent),
      candidate: formatMetric(candidate.value![row.key], row.percent),
      delta: formatMetricDelta(baseline.value![row.key], candidate.value![row.key], {
        percent: row.percent,
      }),
    }));
  });

  async function selectRun(iterationId: string): Promise<void> {
    selectedId.value = iterationId;
    error.value = "";
    try {
      selected.value = await auth.client.getIteration(iterationId);
    } catch (err) {
      error.value = err instanceof Error ? err.message : "加载迭代详情失败";
    }
  }

  async function refresh(preferredId: string | null = selectedId.value): Promise<void> {
    loading.value = true;
    error.value = "";
    try {
      runs.value = await auth.client.listIterations();
      const nextId =
        preferredId && runs.value.some((run) => run.iteration_id === preferredId)
          ? preferredId
          : runs.value[0]?.iteration_id ?? null;
      if (nextId) await selectRun(nextId);
      else {
        selectedId.value = null;
        selected.value = null;
      }
    } catch (err) {
      error.value = err instanceof Error ? err.message : "加载迭代记录失败";
    } finally {
      loading.value = false;
    }
  }

  async function approve(actor: string): Promise<boolean> {
    if (!selected.value || !actor.trim()) return false;
    acting.value = true;
    error.value = "";
    message.value = "";
    try {
      await auth.client.approveIteration(selected.value.iteration_id, actor.trim());
      message.value = "审批完成，候选已通过控制平面原子晋级。";
      await refresh(selected.value.iteration_id);
      return true;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "审批失败";
      return false;
    } finally {
      acting.value = false;
    }
  }

  async function rollback(actor: string, reason: string): Promise<boolean> {
    if (!selected.value || !actor.trim() || !reason.trim()) return false;
    acting.value = true;
    error.value = "";
    message.value = "";
    try {
      await auth.client.rollbackIteration(selected.value.iteration_id, actor.trim(), reason.trim());
      message.value = "回滚完成，运行时规则已恢复到该迭代基线。";
      await refresh(selected.value.iteration_id);
      return true;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "回滚失败";
      return false;
    } finally {
      acting.value = false;
    }
  }

  async function deleteSelected(): Promise<boolean> {
    if (!selected.value || !canDeleteSelected.value) return false;
    const iterationId = selected.value.iteration_id;
    acting.value = true;
    error.value = "";
    message.value = "";
    try {
      await auth.client.deleteIteration(iterationId);
      runs.value = runs.value.filter((run) => run.iteration_id !== iterationId);
      selectedId.value = null;
      selected.value = null;
      message.value = "运行记录已删除";
      return true;
    } catch (err) {
      error.value = err instanceof Error ? err.message : "删除运行记录失败";
      return false;
    } finally {
      acting.value = false;
    }
  }

  function reset(): void {
    runs.value = [];
    selectedId.value = null;
    selected.value = null;
    error.value = "";
    message.value = "";
  }

  return {
    runs,
    selectedId,
    selected,
    loading,
    acting,
    error,
    message,
    resultPresentation,
    baseline,
    candidate,
    qualityGate,
    datasetIdentity,
    datasetPresentation,
    canApproveSelected,
    canRollbackSelected,
    canDeleteSelected,
    datasetExclusions,
    metricRows,
    refresh,
    selectRun,
    approve,
    rollback,
    deleteSelected,
    reset,
  };
});

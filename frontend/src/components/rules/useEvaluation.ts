/*
 * Evaluation dashboard state. The dashboard owns the trend record; real
 * samples and feedback are refreshed through the injected callback so the
 * page keeps owning cross-section orchestration.
 */
import { ref, type ComputedRef } from "vue";

import type { ApiClient } from "../../api";
import type { EvaluationSummary } from "../../types";

export function useEvaluation(
  client: ComputedRef<ApiClient>,
  canWrite: ComputedRef<boolean>,
  refreshRelated: () => Promise<void>,
) {
  const evaluation = ref<EvaluationSummary | null>(null);
  const refreshing = ref(false);
  const notice = ref("");
  const error = ref("");

  async function loadEvaluation(record = true) {
    refreshing.value = true;
    error.value = "";
    if (record) notice.value = "";
    try {
      evaluation.value = record
        ? await client.value.createEvaluationRun()
        : await client.value.evaluationSummary();
      await refreshRelated();
      if (record) notice.value = "已记录本次评估结果。";
    } catch (err) {
      error.value = err instanceof Error ? err.message : "加载评估仪表盘失败";
    } finally {
      refreshing.value = false;
    }
  }

  async function resetEvaluationDashboard() {
    if (!canWrite.value) return;
    refreshing.value = true;
    notice.value = "";
    error.value = "";
    try {
      await client.value.resetEvaluationRuns();
      evaluation.value = await client.value.evaluationSummary();
      await refreshRelated();
      notice.value = "评估趋势已重置，真实样本、规则和反馈未受影响。";
    } catch (err) {
      error.value = err instanceof Error ? err.message : "重置评估趋势失败";
    } finally {
      refreshing.value = false;
    }
  }

  return {
    evaluation,
    evaluationRefreshing: refreshing,
    evaluationNotice: notice,
    evaluationError: error,
    loadEvaluation,
    resetEvaluationDashboard,
  };
}

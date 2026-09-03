import { ref, type ComputedRef, type Ref } from "vue";

import { ApiClient } from "./api";
import type {
  ManualFindingPayload,
  ReviewPerspective,
  ReviewReport,
  ReviewStatus,
} from "./types";
import { useReportArchive } from "./useReportArchive";
import { useReviewJobPolling } from "./useReviewJobPolling";
import { useReviewProgress } from "./useReviewProgress";

interface NavigationScope {
  current(): number;
}

export interface ReviewWorkflowOptions {
  reviewPerspective: Ref<ReviewPerspective>;
  navigationScope: NavigationScope;
  beginOperation: () => number;
  showError: (scopeToken: number, message: string) => void;
  navigateToWorkbench: () => Promise<void>;
  onReportSelected: (report: ReviewReport | null) => void;
  onFindingSelected: (findingId: string | null) => void;
  onFeedbackChanged: () => void;
}

/**
 * Coordinates the synchronous review use case while delegating report archive
 * state and asynchronous polling to focused composables.
 */
export function useReviewWorkflow(
  client: ComputedRef<ApiClient>,
  options: ReviewWorkflowOptions,
) {
  const selectedFile = ref<File | null>(null);
  const uploadSessionKey = ref(0);
  const progress = useReviewProgress();
  const archive = useReportArchive(client, {
    navigationScope: options.navigationScope,
    beginOperation: options.beginOperation,
    showError: options.showError,
    navigateToWorkbench: options.navigateToWorkbench,
    onReportSelected: options.onReportSelected,
  });
  const polling = useReviewJobPolling(client, {
    reviewPerspective: options.reviewPerspective,
    selectedFile,
    busy: archive.busy,
    navigationScope: options.navigationScope,
    beginOperation: options.beginOperation,
    showError: options.showError,
    startProgress: () => progress.startReviewProgress("job"),
    setProgress: progress.setProgress,
    finishProgress: progress.finishProgress,
    resetProgress: progress.resetProgress,
    loadCompletedReport: archive.loadReportFromArchive,
    refreshReports: archive.refreshReports,
  });

  function selectFile(file: File | null) {
    polling.resetJob();
    selectedFile.value = file;
    progress.resetProgress();
  }

  async function runReview() {
    if (!selectedFile.value) return;
    const scopeToken = options.beginOperation();
    polling.stopJobPolling();
    archive.busy.value = true;
    progress.startReviewProgress("sync");
    try {
      localStorage.setItem("contract-agent-review-perspective", options.reviewPerspective.value);
      archive.report.value = await client.value.review(
        selectedFile.value,
        false,
        options.reviewPerspective.value,
      );
      options.onReportSelected(archive.report.value);
      await options.navigateToWorkbench();
      await archive.refreshReports(options.navigationScope.current());
      progress.finishProgress("审查完成");
    } catch (err) {
      options.showError(scopeToken, err instanceof Error ? err.message : "审查失败");
      progress.resetProgress();
    } finally {
      archive.busy.value = false;
    }
  }

  async function setStatus(findingId: string, status: ReviewStatus) {
    if (!archive.report.value) return;
    const scopeToken = options.beginOperation();
    try {
      archive.report.value = await client.value.updateFindingStatus(
        archive.report.value.report_id,
        findingId,
        status,
        archive.report.value.revision,
      );
      options.onFeedbackChanged();
      await archive.refreshReports(scopeToken);
    } catch (err) {
      options.showError(scopeToken, err instanceof Error ? err.message : "更新审查状态失败");
    }
  }

  async function modifyClause(
    findingId: string,
    clauseId: string,
    text: string,
    complete: (success: boolean) => void = () => {},
  ) {
    if (!archive.report.value) {
      complete(false);
      return;
    }
    const scopeToken = options.beginOperation();
    try {
      archive.report.value = await client.value.updateClauseText(
        archive.report.value.report_id,
        clauseId,
        text,
        findingId,
        archive.report.value.revision,
      );
      options.onFindingSelected(findingId);
      options.onFeedbackChanged();
      complete(true);
      await archive.refreshReports(scopeToken);
    } catch (err) {
      complete(false);
      options.showError(scopeToken, err instanceof Error ? err.message : "修改合同内容失败");
    }
  }

  async function addManualFinding(
    payload: ManualFindingPayload,
    complete: (success: boolean) => void = () => {},
  ) {
    if (!archive.report.value) {
      complete(false);
      return;
    }
    const scopeToken = options.beginOperation();
    try {
      const beforeIds = new Set(archive.report.value.findings.map((finding) => finding.id));
      archive.report.value = await client.value.addManualFinding(
        archive.report.value.report_id,
        payload,
        archive.report.value.revision,
      );
      const added = archive.report.value.findings.find((finding) => !beforeIds.has(finding.id));
      options.onFindingSelected(
        added?.id
          ?? archive.report.value.findings[archive.report.value.findings.length - 1]?.id
          ?? null,
      );
      options.onFeedbackChanged();
      complete(true);
      await archive.refreshReports(scopeToken);
    } catch (err) {
      complete(false);
      options.showError(scopeToken, err instanceof Error ? err.message : "添加人工发现失败");
    }
  }

  function resetWorkflow() {
    polling.resetJob();
    archive.report.value = null;
    options.onReportSelected(null);
    selectedFile.value = null;
    uploadSessionKey.value += 1;
    progress.resetProgress();
  }

  function clearSession() {
    resetWorkflow();
    archive.clearReports();
  }

  return {
    ...archive,
    ...polling,
    selectedFile,
    uploadSessionKey,
    reviewProgress: progress.reviewProgress,
    selectFile,
    runReview,
    setStatus,
    modifyClause,
    addManualFinding,
    resetWorkflow,
    clearSession,
  };
}

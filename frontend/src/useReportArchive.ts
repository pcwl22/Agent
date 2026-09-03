import { ref, type ComputedRef } from "vue";

import { ApiClient } from "./api";
import type { ReportListItem, ReviewReport } from "./types";

const REPORT_PAGE_SIZE = 50;

interface NavigationScope {
  current(): number;
}

export interface ReportArchiveOptions {
  navigationScope: NavigationScope;
  beginOperation: () => number;
  showError: (scopeToken: number, message: string) => void;
  navigateToWorkbench: () => Promise<void>;
  onReportSelected: (report: ReviewReport | null) => void;
}

/** Owns report selection, archive pagination and archive mutations. */
export function useReportArchive(
  client: ComputedRef<ApiClient>,
  options: ReportArchiveOptions,
) {
  const reports = ref<ReportListItem[]>([]);
  const reportsHasMore = ref(false);
  const reportsNextCursor = ref<string | null>(null);
  const report = ref<ReviewReport | null>(null);
  const busy = ref(false);

  async function refreshReports(scopeToken = options.navigationScope.current()) {
    try {
      const page = await client.value.listReports(REPORT_PAGE_SIZE);
      reports.value = page.items;
      reportsHasMore.value = page.has_more;
      reportsNextCursor.value = page.next_cursor ?? null;
    } catch (err) {
      options.showError(
        scopeToken,
        err instanceof Error ? `加载报告列表失败：${err.message}` : "加载报告列表失败",
      );
    }
  }

  async function loadMoreReports() {
    const scopeToken = options.navigationScope.current();
    try {
      const page = await client.value.listReports(REPORT_PAGE_SIZE, reportsNextCursor.value);
      const existing = new Set(reports.value.map((item) => item.report_id));
      reports.value.push(...page.items.filter((item) => !existing.has(item.report_id)));
      reportsHasMore.value = page.has_more;
      reportsNextCursor.value = page.next_cursor ?? null;
    } catch (err) {
      options.showError(
        scopeToken,
        err instanceof Error ? `加载更多报告失败：${err.message}` : "加载更多报告失败",
      );
    }
  }

  async function loadReport(reportId: string): Promise<boolean> {
    const scopeToken = options.beginOperation();
    busy.value = true;
    try {
      report.value = await client.value.getReport(reportId);
      options.onReportSelected(report.value);
      return true;
    } catch (err) {
      options.showError(scopeToken, err instanceof Error ? err.message : "加载报告失败");
      return false;
    } finally {
      busy.value = false;
    }
  }

  async function loadReportFromArchive(reportId: string) {
    if (await loadReport(reportId)) await options.navigateToWorkbench();
  }

  async function deleteReportFromArchive(reportId: string) {
    const scopeToken = options.beginOperation();
    busy.value = true;
    reports.value = reports.value.filter((item) => item.report_id !== reportId);
    try {
      await client.value.deleteReport(reportId);
      if (report.value?.report_id === reportId) {
        report.value = null;
        options.onReportSelected(null);
      }
      await refreshReports(scopeToken);
    } catch (err) {
      options.showError(scopeToken, err instanceof Error ? err.message : "删除报告失败");
      await refreshReports(scopeToken);
    } finally {
      busy.value = false;
    }
  }

  function clearReports() {
    report.value = null;
    reports.value = [];
    reportsHasMore.value = false;
    reportsNextCursor.value = null;
    options.onReportSelected(null);
  }

  return {
    reports,
    reportsHasMore,
    reportsNextCursor,
    report,
    busy,
    refreshReports,
    loadMoreReports,
    loadReport,
    loadReportFromArchive,
    deleteReportFromArchive,
    clearReports,
  };
}

import { ref } from "vue";
import { defineStore } from "pinia";
import type { ReportListItem } from "@/types";
import { useAuthStore } from "./auth";

const REPORT_PAGE_SIZE = 50;

export const useReportsStore = defineStore("reports", () => {
  const auth = useAuthStore();

  const items = ref<ReportListItem[]>([]);
  const hasMore = ref(false);
  const nextCursor = ref<string | null>(null);
  const loading = ref(false);
  const loadingMore = ref(false);
  const error = ref("");

  async function refresh(): Promise<void> {
    if (!auth.capabilities?.contract_review) return;
    loading.value = true;
    error.value = "";
    try {
      const page = await auth.client.listReports(REPORT_PAGE_SIZE);
      items.value = page.items;
      hasMore.value = page.has_more;
      nextCursor.value = page.next_cursor ?? null;
    } catch (err) {
      error.value = err instanceof Error ? `加载报告列表失败：${err.message}` : "加载报告列表失败";
    } finally {
      loading.value = false;
    }
  }

  async function loadMore(): Promise<void> {
    if (!hasMore.value || loadingMore.value) return;
    loadingMore.value = true;
    error.value = "";
    try {
      const page = await auth.client.listReports(REPORT_PAGE_SIZE, nextCursor.value);
      const existing = new Set(items.value.map((item) => item.report_id));
      items.value.push(...page.items.filter((item) => !existing.has(item.report_id)));
      hasMore.value = page.has_more;
      nextCursor.value = page.next_cursor ?? null;
    } catch (err) {
      error.value = err instanceof Error ? `加载更多报告失败：${err.message}` : "加载更多报告失败";
    } finally {
      loadingMore.value = false;
    }
  }

  async function deleteReport(reportId: string): Promise<boolean> {
    error.value = "";
    const previous = items.value;
    items.value = items.value.filter((item) => item.report_id !== reportId);
    try {
      await auth.client.deleteReport(reportId);
      await refresh();
      return true;
    } catch (err) {
      items.value = previous;
      error.value = err instanceof Error ? err.message : "删除报告失败";
      return false;
    }
  }

  function clear(): void {
    items.value = [];
    hasMore.value = false;
    nextCursor.value = null;
    error.value = "";
  }

  return {
    items,
    hasMore,
    nextCursor,
    loading,
    loadingMore,
    error,
    refresh,
    loadMore,
    deleteReport,
    clear,
  };
});

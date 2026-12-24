<template>
  <section class="page-container reports-view">
    <t-alert
      v-if="reports.error"
      theme="error"
      :message="reports.error"
      close
      @close="reports.error = ''"
    />

    <t-card title="历史审查报告归档" subtitle="查看已持久化的合同审查报告，一键回到工作台继续人工复核或导出。" :bordered="true">
      <template #actions>
        <t-space size="small">
          <t-input
            v-model="keyword"
            clearable
            size="small"
            placeholder="搜索合同名称或类型..."
            class="archive-search-input"
          />
          <t-button variant="outline" size="small" :loading="reports.loading" @click="reports.refresh()">
            <template #icon><RefreshIcon /></template>
            刷新
          </t-button>
        </t-space>
      </template>

      <t-table
        :data="filteredReports"
        :columns="columns"
        row-key="report_id"
        table-layout="fixed"
        :loading="reports.loading && !reports.items.length"
        empty="暂无历史审查报告"
        hover
      >
        <template #contract_name="{ row }">
          <t-link theme="primary" @click="openReport(row.report_id)">
            <strong>{{ row.contract_name }}</strong>
          </t-link>
        </template>

        <template #risk_summary="{ row }">
          <div class="risk-tags-wrap">
            <t-tag size="small" variant="light">总计 {{ row.total_findings }}</t-tag>
            <t-tag v-if="row.high > 0" size="small" theme="danger" variant="light">高危 {{ row.high }}</t-tag>
            <t-tag v-if="row.medium > 0" size="small" theme="warning" variant="light">中危 {{ row.medium }}</t-tag>
          </div>
        </template>

        <template #created_at="{ row }">
          <span class="created-at-text">{{ formatDate(row.created_at) }}</span>
        </template>

        <template #actions="{ row }">
          <div class="report-row-actions">
            <t-button size="small" theme="primary" variant="text" class="compact-action-btn" @click="openReport(row.report_id)">
              打开复核
            </t-button>
            <t-popconfirm
              v-if="allowDeleteReport"
              content="确认删除该历史报告？删除后不可从归档恢复。"
              theme="danger"
              @confirm="handleDelete(row.report_id)"
            >
              <t-button size="small" theme="danger" variant="text" class="compact-action-btn">
                <template #icon><DeleteIcon /></template>
                删除
              </t-button>
            </t-popconfirm>
          </div>
        </template>
      </t-table>

      <div v-if="reports.hasMore" class="load-more-row">
        <t-button variant="outline" :loading="reports.loadingMore" @click="reports.loadMore()">
          加载更多报告
        </t-button>
      </div>
    </t-card>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { MessagePlugin } from "tdesign-vue-next";
import { DeleteIcon, RefreshIcon } from "tdesign-icons-vue-next";
import { canDeleteReport } from "@/router/permissions";
import { useAuthStore } from "@/stores/auth";
import { useReportsStore } from "@/stores/reports";
import { useReviewStore } from "@/stores/review";
import { formatDate } from "@/utils/format";

const router = useRouter();
const auth = useAuthStore();
const reports = useReportsStore();
const review = useReviewStore();
const keyword = ref("");

const allowDeleteReport = computed(() => canDeleteReport(auth.identity));

const columns = computed(() => [
  { colKey: "contract_name", title: "合同名称", minWidth: 160, ellipsis: true },
  { colKey: "contract_type", title: "合同类型", width: 104, ellipsis: true },
  { colKey: "risk_summary", title: "风险汇总", minWidth: 136, width: 152 },
  { colKey: "created_at", title: "生成时间", width: 142 },
  { colKey: "actions", title: "操作", width: allowDeleteReport.value ? 138 : 96, fixed: "right" as const },
]);

const filteredReports = computed(() => {
  const kw = keyword.value.trim().toLocaleLowerCase();
  if (!kw) return reports.items;
  return reports.items.filter(
    (item) =>
      item.contract_name.toLocaleLowerCase().includes(kw) ||
      item.contract_type.toLocaleLowerCase().includes(kw) ||
      item.report_id.toLocaleLowerCase().includes(kw),
  );
});

async function openReport(reportId: string): Promise<void> {
  if (await review.loadReport(reportId)) {
    await router.push({ name: "workbench", params: { reportId } });
  }
}

async function handleDelete(reportId: string): Promise<void> {
  const ok = await reports.deleteReport(reportId);
  if (ok) {
    if (review.report?.report_id === reportId) {
      review.resetWorkflow();
    }
    MessagePlugin.success("历史报告已删除");
  }
}

onMounted(() => {
  void reports.refresh();
});
</script>

<style scoped>
.reports-view :deep(.t-card__header) {
  flex-wrap: wrap;
  gap: 10px;
}

.reports-view :deep(.t-card__body) {
  min-width: 0;
}

.archive-search-input {
  width: 220px;
  max-width: 100%;
}

.risk-tags-wrap {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.created-at-text {
  font-size: 12px;
  color: var(--td-text-color-secondary);
  white-space: nowrap;
}

.report-row-actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  white-space: nowrap;
}

.compact-action-btn {
  padding: 0 6px;
}

.load-more-row {
  margin-top: 16px;
  display: flex;
  justify-content: center;
}

@media (max-width: 640px) {
  .archive-search-input {
    width: 160px;
  }
}
</style>

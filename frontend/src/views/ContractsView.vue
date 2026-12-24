<template>
  <section class="page-container contracts-view">
    <t-alert
      v-if="contracts.error"
      theme="error"
      :message="contracts.error"
      close
      @close="contracts.error = ''"
    />

    <t-card title="上传并启动合同任务" subtitle="上传合同后将持久化在当前租户下，可跟踪四阶段 Agent 异步进度。" :bordered="true">
      <div class="upload-row">
        <div class="file-input-wrap">
          <input
            ref="fileInputRef"
            type="file"
            accept=".pdf,.docx,.txt"
            :disabled="contracts.busy"
            aria-label="合同文件"
            @change="onFileSelect"
          />
        </div>
        <t-select
          v-model="contracts.perspective"
          :options="perspectiveSelectOptions"
          :disabled="contracts.busy"
          class="perspective-select"
          aria-label="审查视角"
        />
        <t-button
          theme="primary"
          :disabled="contracts.busy || !contracts.selectedFile"
          :loading="contracts.busy"
          @click="handleUploadAndReview"
        >
          上传并开始审查
        </t-button>
      </div>
    </t-card>

    <AgentExecutionCard
      v-if="contracts.activeJob"
      :task="contracts.activeTask"
      :busy="contracts.busy"
      @refresh="contracts.refreshTask(false)"
      @retry="contracts.retryJob()"
      @open-report="openReportInWorkbench"
    />

    <t-card title="租户合同清单" :bordered="true">
      <template #actions>
        <t-button variant="outline" size="small" :loading="contracts.loading" @click="contracts.refreshContracts(false)">
          <template #icon><RefreshIcon /></template>
          刷新合同
        </t-button>
      </template>

      <t-table
        :data="contracts.items"
        :columns="columns"
        row-key="contract_id"
        table-layout="fixed"
        :loading="contracts.loading && !contracts.items.length"
        empty="暂无合同，上传第一份合同开始审查。"
        hover
        size="medium"
      >
        <template #status="{ row }">
          <t-tag :theme="contractStatusTheme(row.status)" variant="light" size="small">
            {{ contractStatusText[row.status as ContractItem["status"]] ?? row.status }}
          </t-tag>
        </template>

        <template #created_at="{ row }">
          <span class="created-at-text">{{ formatDate(row.created_at) }}</span>
        </template>

        <template #actions="{ row }">
          <div class="contract-row-actions">
            <t-button
              v-if="row.latest_task_id"
              size="small"
              variant="text"
              theme="primary"
              class="compact-action-btn"
              @click="selectTask(row.latest_task_id)"
            >
              查看进度
            </t-button>
            <t-button
              v-if="row.task_status === 'succeeded' && row.report_id"
              size="small"
              variant="text"
              theme="success"
              class="compact-action-btn"
              :disabled="contracts.busy"
              @click="openContractReport(row)"
            >
              查看报告
            </t-button>
            <t-button
              size="small"
              variant="outline"
              class="compact-action-btn"
              :disabled="contracts.busy || row.status === 'reviewing'"
              @click="handleReviewExisting(row)"
            >
              {{ row.latest_task_id ? "重新审查" : "开始审查" }}
            </t-button>
          </div>
        </template>
      </t-table>

      <div v-if="contracts.hasMore" class="load-more-row">
        <t-button variant="outline" :loading="contracts.loading" @click="contracts.refreshContracts(true)">
          加载更多
        </t-button>
      </div>
    </t-card>
  </section>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { RefreshIcon } from "tdesign-icons-vue-next";
import AgentExecutionCard from "@/components/contracts/AgentExecutionCard.vue";
import { useContractsStore } from "@/stores/contracts";
import type { ContractItem } from "@/types";
import { formatDate } from "@/utils/format";

const route = useRoute();
const router = useRouter();
const contracts = useContractsStore();
const fileInputRef = ref<HTMLInputElement | null>(null);

const perspectiveSelectOptions = [
  { label: "中立视角", value: "neutral" },
  { label: "甲方视角", value: "party_a" },
  { label: "乙方视角", value: "party_b" },
];

const contractStatusText: Record<ContractItem["status"], string> = {
  uploaded: "待审查",
  reviewing: "审查中",
  completed: "已完成",
  failed: "审查失败",
};

function contractStatusTheme(status: ContractItem["status"]): "default" | "primary" | "success" | "danger" {
  return {
    uploaded: "default" as const,
    reviewing: "primary" as const,
    completed: "success" as const,
    failed: "danger" as const,
  }[status];
}

const columns = [
  { colKey: "filename", title: "合同文件名", ellipsis: true, minWidth: 140 },
  { colKey: "contract_type", title: "合同类型", width: 96, ellipsis: true },
  { colKey: "status", title: "状态", width: 84 },
  { colKey: "created_at", title: "上传时间", width: 136 },
  { colKey: "actions", title: "操作", width: 192, fixed: "right" as const },
];

function onFileSelect(event: Event): void {
  const input = event.target as HTMLInputElement;
  contracts.selectedFile = input.files?.[0] ?? null;
  contracts.uploadedContract = null;
}

async function selectTask(taskId: string): Promise<void> {
  contracts.error = "";
  if (route.params.taskId === taskId) {
    contracts.watchTask(taskId);
  } else {
    await router.replace({ name: "contracts", params: { taskId } });
  }
}

async function handleUploadAndReview(): Promise<void> {
  const taskId = await contracts.uploadAndReview();
  if (taskId) {
    if (fileInputRef.value) fileInputRef.value.value = "";
    await selectTask(taskId);
  }
}

async function handleReviewExisting(contract: ContractItem): Promise<void> {
  const taskId = await contracts.reviewExisting(contract);
  if (taskId) {
    await selectTask(taskId);
  }
}

async function openContractReport(contract: ContractItem): Promise<void> {
  if (contract.report_id) {
    await openReportInWorkbench(contract.report_id);
    return;
  }
  const reportId = await contracts.fetchContractReportId(contract.contract_id);
  if (reportId) {
    await openReportInWorkbench(reportId);
  }
}

async function openReportInWorkbench(reportId: string): Promise<void> {
  await router.push({ name: "workbench", params: { reportId } });
}

watch(
  () => route.params.taskId,
  (value) => {
    if (typeof value === "string" && value) {
      contracts.watchTask(value);
    } else {
      contracts.clearTask();
    }
  },
  { immediate: true },
);

onMounted(() => {
  void contracts.refreshContracts(false);
});

onBeforeUnmount(() => {
  contracts.stopPolling();
});
</script>

<style scoped>
.upload-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.file-input-wrap {
  flex: 1;
  min-width: 220px;
}

.perspective-select {
  width: 140px;
}

.contracts-view :deep(.t-card__body) {
  min-width: 0;
}

.created-at-text {
  font-size: 12px;
  color: var(--td-text-color-secondary);
  white-space: nowrap;
}

.contract-row-actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  white-space: nowrap;
}

.compact-action-btn {
  padding: 0 5px;
}

.load-more-row {
  margin-top: 16px;
  display: flex;
  justify-content: center;
}
</style>

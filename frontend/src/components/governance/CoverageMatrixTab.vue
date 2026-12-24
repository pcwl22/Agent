<template>
  <div class="governance-tab-stack">
    <div class="section-header-bar">
      <div>
        <strong>风险覆盖矩阵</strong>
        <small>
          按核心法律风险主题实时检测当前规则、真实样本与人工反馈覆盖度
          <template v-if="gov.coverageLastChecked"> · 最近检测：{{ formatDate(gov.coverageLastChecked) }}</template>
        </small>
      </div>
      <t-button variant="outline" size="small" :loading="gov.coverageRefreshing" @click="gov.refreshCoverage()">
        <template #icon><RefreshIcon /></template>
        刷新检测
      </t-button>
    </div>

    <t-alert v-if="gov.coverageError" theme="error" :message="gov.coverageError" />

    <t-table
      :data="gov.coverageRows"
      :columns="columns"
      row-key="topic"
      :loading="gov.coverageRefreshing"
      bordered
      hover
    >
      <template #topic="{ row }">
        <strong>{{ row.topic }}</strong>
      </template>

      <template #level="{ row }">
        <t-tag size="small" :theme="row.levelTheme" variant="light">{{ row.level }}</t-tag>
      </template>

      <template #priority="{ row }">
        <t-tag size="small" :theme="row.priorityTheme" variant="outline">{{ row.priority }}</t-tag>
      </template>
    </t-table>
  </div>
</template>

<script setup lang="ts">
import { onMounted } from "vue";
import { RefreshIcon } from "tdesign-icons-vue-next";
import { useGovernanceStore } from "@/stores/governance";
import { formatDate } from "@/utils/format";

const gov = useGovernanceStore();

const columns = [
  { colKey: "topic", title: "风险主题", width: 180 },
  { colKey: "source", title: "当前规则来源", width: 170 },
  { colKey: "level", title: "覆盖状态", width: 100 },
  { colKey: "priority", title: "优先级", width: 90 },
  { colKey: "next", title: "下一步补强建议", minWidth: 280 },
];

onMounted(() => {
  void gov.refreshCoverage();
});
</script>

<style scoped>
.governance-tab-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.section-header-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}

.section-header-bar small {
  display: block;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}
</style>

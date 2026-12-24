<template>
  <div class="governance-tab-stack">
    <div class="section-header-bar">
      <div>
        <strong>评估仪表盘</strong>
        <small>持续跟踪样本集平均召回率、漏报、违规命中与规则演进稳定性。</small>
      </div>
      <t-space size="small">
        <t-button
          theme="primary"
          size="small"
          :loading="gov.evaluationRefreshing"
          @click="gov.loadEvaluation(gov.evaluationCanWrite)"
        >
          <template #icon><RefreshIcon /></template>
          {{ gov.evaluationCanWrite ? "执行评估并记录" : "刷新预览" }}
        </t-button>
        <t-popconfirm
          content="确认清空历史趋势记录？真实样本与规则本身不受影响。"
          @confirm="gov.resetEvaluation()"
        >
          <t-button
            variant="outline"
            size="small"
            :disabled="gov.evaluationRefreshing || !gov.evaluationCanWrite"
          >
            重置趋势
          </t-button>
        </t-popconfirm>
      </t-space>
    </div>

    <t-alert v-if="gov.evaluationNotice" theme="success" :message="gov.evaluationNotice" />
    <t-alert v-if="gov.evaluationError" theme="error" :message="gov.evaluationError" />

    <div v-if="gov.evaluation" class="eval-kpi-grid">
      <t-card size="small" :bordered="true">
        <span class="kpi-label">平均召回率</span>
        <strong class="kpi-num">{{ formatPercent(gov.evaluation.average_recall) }}</strong>
        <small class="kpi-sub">{{ gov.evaluation.passed }} / {{ gov.evaluation.cases }} 个样本通过</small>
      </t-card>
      <t-card size="small" :bordered="true">
        <span class="kpi-label">漏报数</span>
        <strong class="kpi-num">{{ gov.evaluation.missed }}</strong>
        <small class="kpi-sub">期望命中但未触发规则</small>
      </t-card>
      <t-card size="small" :bordered="true">
        <span class="kpi-label">违规命中</span>
        <strong class="kpi-num">{{ gov.evaluation.violations }}</strong>
        <small class="kpi-sub">禁止触发规则却产生命中</small>
      </t-card>
      <t-card size="small" :bordered="true">
        <span class="kpi-label">未标注命中</span>
        <strong class="kpi-num">{{ gov.evaluation.unexpected }}</strong>
        <small class="kpi-sub">待复核的新增触发项</small>
      </t-card>
    </div>

    <t-card title="召回与问题趋势图" :bordered="true" size="small">
      <EvaluationTrendChart v-if="gov.evaluation?.trend.length" :trend="gov.evaluation.trend" height="270px" />
      <t-empty v-else description="暂无历史趋势记录，可点击上方执行评估积累趋势曲线" />
    </t-card>

    <t-card title="样本评估明细" :bordered="true" size="small">
      <t-table
        :data="gov.evaluation?.results ?? []"
        :columns="caseColumns"
        row-key="file"
        table-layout="fixed"
        size="small"
        hover
        empty="暂无评估用例明细"
      >
        <template #passed="{ row }">
          <t-tag size="small" :theme="row.passed ? 'success' : 'danger'" variant="light">
            {{ row.passed ? "通过" : "失败" }}
          </t-tag>
        </template>
        <template #recall="{ row }">{{ formatPercent(row.recall) }}</template>
        <template #missed="{ row }">{{ row.missed.length }}</template>
        <template #violations="{ row }">{{ row.violations.length }}</template>
        <template #unexpected="{ row }">{{ row.unexpected.length }}</template>
      </t-table>
    </t-card>
  </div>
</template>

<script setup lang="ts">
import { onMounted } from "vue";
import { RefreshIcon } from "tdesign-icons-vue-next";
import EvaluationTrendChart from "@/components/charts/EvaluationTrendChart.vue";
import { useGovernanceStore } from "@/stores/governance";
import { formatPercent } from "@/utils/format";

const gov = useGovernanceStore();

const caseColumns = [
  { colKey: "file", title: "样本文件 / 标识", minWidth: 170, ellipsis: true },
  { colKey: "passed", title: "结果", width: 80 },
  { colKey: "recall", title: "召回率", width: 84 },
  { colKey: "missed", title: "漏报", width: 68 },
  { colKey: "violations", title: "违规", width: 68 },
  { colKey: "unexpected", title: "未标注", width: 76 },
];

onMounted(() => {
  if (!gov.evaluation) {
    void gov.loadEvaluation(false);
  }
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
  flex-wrap: wrap;
  gap: 12px;
}

.section-header-bar small {
  display: block;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.eval-kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 12px;
}

.kpi-label {
  display: block;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.kpi-num {
  display: block;
  margin: 6px 0 2px;
  font-size: 22px;
}

.kpi-sub {
  font-size: 12px;
  color: var(--td-text-color-placeholder);
}
</style>

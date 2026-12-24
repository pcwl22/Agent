<template>
  <t-card :bordered="true" class="findings-workspace-card">
    <template #header>
      <div class="findings-head">
        <div>
          <h3>审查发现与复核</h3>
          <small>显示 {{ findings.length }} / {{ totalCount }} 项 · 按风险权重排序</small>
        </div>
        <t-button theme="primary" variant="outline" size="small" @click="manualDialogOpen = true">
          <template #icon><AddIcon /></template>
          补充人工发现
        </t-button>
      </div>
    </template>

    <div class="findings-summary-panel">
      <RiskPieChart
        :high="report.summary.high"
        :medium="report.summary.medium"
        :low="report.summary.low"
        :info="report.summary.info"
        height="136px"
        class="summary-pie"
      />
      <div class="summary-counters">
        <div class="counter-tile risk-high">
          <span>高危</span>
          <strong>{{ report.summary.high }}</strong>
        </div>
        <div class="counter-tile risk-medium">
          <span>中危</span>
          <strong>{{ report.summary.medium }}</strong>
        </div>
        <div class="counter-tile risk-low">
          <span>低危</span>
          <strong>{{ report.summary.low }}</strong>
        </div>
        <div class="counter-tile risk-info">
          <span>提示</span>
          <strong>{{ report.summary.info }}</strong>
        </div>
      </div>
    </div>

    <div class="filters-bar">
      <t-select
        :value="riskFilter"
        :options="riskOptions"
        size="small"
        class="filter-select"
        aria-label="按风险等级筛选"
        @change="emit('update:riskFilter', $event as RiskLevel | 'all')"
      />
      <t-select
        :value="statusFilter"
        :options="statusOptions"
        size="small"
        class="filter-select"
        aria-label="按复核状态筛选"
        @change="emit('update:statusFilter', $event as ReviewStatus | 'all')"
      />
      <t-input
        :value="keywordFilter"
        size="small"
        clearable
        placeholder="搜索发现标题、条款引用、规则 ID..."
        class="filter-search"
        @change="emit('update:keywordFilter', String($event))"
      />
    </div>

    <div class="findings-list-scroll">
      <article
        v-for="finding in findings"
        :key="finding.id"
        class="finding-card-item"
        :class="{ active: activeFindingId === finding.id }"
        @click="$emit('selectFinding', finding.id)"
      >
        <div class="finding-top">
          <div class="finding-badges">
            <t-tag size="small" :theme="riskTagTheme[finding.risk_level]" variant="light">
              {{ riskLabel[finding.risk_level] }}
            </t-tag>
            <t-tag size="small" :theme="statusTagTheme[finding.review_status]" variant="outline">
              {{ statusLabel[finding.review_status] }}
            </t-tag>
            <t-tag size="small" variant="light">{{ sourceText(finding.evidence.source_type) }}</t-tag>
          </div>
          <span v-if="finding.evidence.rule_id" class="mono-code rule-id-badge">
            {{ finding.evidence.rule_id }}
          </span>
        </div>

        <h4 class="finding-title">{{ finding.title }}</h4>

        <p class="finding-detail">{{ finding.detail }}</p>

        <div v-if="finding.suggestion" class="finding-box suggestion-box">
          <strong>处理建议</strong>
          <p>{{ finding.suggestion }}</p>
        </div>

        <div v-if="rewriteSuggestionOf(finding)" class="finding-box rewrite-box">
          <strong>AI 整改建议文本</strong>
          <p>{{ rewriteSuggestionOf(finding) }}</p>
        </div>

        <blockquote v-if="finding.evidence.quote" class="finding-quote">
          “{{ finding.evidence.quote }}”
        </blockquote>

        <div v-if="finding.legal_basis?.length" class="legal-basis-block">
          <strong>法规 / 制度依据</strong>
          <div v-for="(basis, idx) in finding.legal_basis" :key="idx" class="basis-row">
            <small>{{ basis.source }} · {{ basis.section }}</small>
            <p>{{ basis.excerpt }}</p>
          </div>
        </div>

        <div class="finding-actions" @click.stop>
          <t-button
            size="small"
            theme="primary"
            variant="outline"
            @click="$emit('openEditDrawer', finding)"
          >
            <template #icon><EditIcon /></template>
            修改与 Diff
          </t-button>
          <t-button
            size="small"
            :theme="finding.review_status === 'confirmed' ? 'primary' : 'default'"
            :variant="finding.review_status === 'confirmed' ? 'base' : 'outline'"
            @click="onSetStatus(finding, 'confirmed')"
          >
            <template #icon><CheckCircleIcon /></template>
            确认
          </t-button>
          <t-button
            size="small"
            :theme="finding.review_status === 'dismissed' ? 'warning' : 'default'"
            :variant="finding.review_status === 'dismissed' ? 'base' : 'outline'"
            @click="onSetStatus(finding, 'dismissed')"
          >
            <template #icon><CloseCircleIcon /></template>
            误报
          </t-button>
        </div>
      </article>

      <t-empty v-if="!findings.length" description="当前筛选条件下暂无匹配的风险发现" />
    </div>

    <t-dialog
      v-model:visible="manualDialogOpen"
      header="补充人工风险发现"
      width="560px"
      :confirm-btn="{ content: '提交发现', theme: 'primary', loading: submittingManual }"
      @confirm="submitManualFinding"
    >
      <t-form label-align="top">
        <div class="manual-grid">
          <t-form-item label="风险等级">
            <t-select v-model="manualForm.risk_level" :options="manualRiskOptions" />
          </t-form-item>
          <t-form-item label="发现类型">
            <t-select v-model="manualForm.finding_type" :options="manualTypeOptions" />
          </t-form-item>
        </div>
        <t-form-item label="关联条款">
          <t-select v-model="manualForm.clause_id" :options="clauseOptions" clearable placeholder="不关联具体条款" />
        </t-form-item>
        <t-form-item label="标题" required>
          <t-input v-model.trim="manualForm.title" placeholder="例如：人工补充付款暂停风险" />
        </t-form-item>
        <t-form-item label="问题说明" required>
          <t-textarea v-model.trim="manualForm.detail" :autosize="{ minRows: 3 }" placeholder="说明机器未识别出的风险点" />
        </t-form-item>
        <t-form-item label="修改建议">
          <t-textarea v-model.trim="manualForm.suggestion" :autosize="{ minRows: 2 }" placeholder="给出建议条款或处理方向" />
        </t-form-item>
      </t-form>
    </t-dialog>
  </t-card>
</template>

<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import { MessagePlugin } from "tdesign-vue-next";
import { AddIcon, CheckCircleIcon, CloseCircleIcon, EditIcon } from "tdesign-icons-vue-next";
import RiskPieChart from "@/components/charts/RiskPieChart.vue";
import type {
  Finding,
  ManualFindingPayload,
  ReviewReport,
  ReviewStatus,
  RiskLevel,
} from "@/types";
import { rewriteSuggestionOf } from "@/utils/findings";
import {
  riskLabel,
  riskOptions,
  riskTagTheme,
  sourceText,
  statusLabel,
  statusOptions,
  statusTagTheme,
} from "@/utils/labels";

const props = defineProps<{
  report: ReviewReport;
  findings: Finding[];
  totalCount: number;
  activeFindingId: string | null;
  riskFilter: RiskLevel | "all";
  statusFilter: ReviewStatus | "all";
  keywordFilter: string;
}>();

const emit = defineEmits<{
  "update:riskFilter": [value: RiskLevel | "all"];
  "update:statusFilter": [value: ReviewStatus | "all"];
  "update:keywordFilter": [value: string];
  selectFinding: [findingId: string];
  setStatus: [findingId: string, status: ReviewStatus];
  openEditDrawer: [finding: Finding];
  addManualFinding: [payload: ManualFindingPayload, done: (ok: boolean) => void];
}>();

const manualDialogOpen = ref(false);
const submittingManual = ref(false);

const manualForm = reactive<{
  risk_level: RiskLevel;
  finding_type: string;
  clause_id: string;
  title: string;
  detail: string;
  suggestion: string;
}>({
  risk_level: "high",
  finding_type: "risky_clause",
  clause_id: "",
  title: "",
  detail: "",
  suggestion: "",
});

const manualRiskOptions = [
  { label: "高危", value: "high" },
  { label: "中危", value: "medium" },
  { label: "低危", value: "low" },
  { label: "提示", value: "info" },
];

const manualTypeOptions = [
  { label: "风险条款", value: "risky_clause" },
  { label: "缺失条款", value: "missing_clause" },
  { label: "表述模糊", value: "ambiguous" },
  { label: "对我方不利", value: "unfavorable" },
  { label: "合规问题", value: "compliance" },
];

const clauseOptions = computed(() =>
  props.report.clauses.map((c) => ({
    label: `${c.heading || `条款 #${c.index + 1}`} · ${c.text.slice(0, 28)}`,
    value: c.id,
  })),
);

function onSetStatus(finding: Finding, status: ReviewStatus): void {
  emit("selectFinding", finding.id);
  emit("setStatus", finding.id, status);
}

function submitManualFinding(): void {
  if (!manualForm.title.trim() || !manualForm.detail.trim()) {
    MessagePlugin.warning("请填写发现标题和问题说明");
    return;
  }
  submittingManual.value = true;
  emit(
    "addManualFinding",
    {
      ...manualForm,
      clause_id: manualForm.clause_id || null,
    },
    (ok) => {
      submittingManual.value = false;
      if (ok) {
        manualDialogOpen.value = false;
        manualForm.title = "";
        manualForm.detail = "";
        manualForm.suggestion = "";
        manualForm.clause_id = "";
        MessagePlugin.success("已添加人工补充发现");
      }
    },
  );
}
</script>

<style scoped>
.findings-workspace-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: calc(100vh - 200px);
  min-height: 520px;
}

.findings-workspace-card :deep(.t-card__body) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px;
}

.findings-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  gap: 12px;
}

.findings-head h3 {
  margin: 0;
  font-size: 15px;
}

.findings-head small {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.findings-summary-panel {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  align-items: center;
  padding: 8px 10px;
  border-radius: var(--td-radius-default);
  background: var(--td-bg-color-secondarycontainer);
  border: 1px solid var(--td-component-stroke);
}

.summary-counters {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 8px;
}

.counter-tile {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 10px;
  border-radius: 4px;
  font-size: 12px;
}

.counter-tile.risk-high {
  background: var(--risk-high-bg);
  color: var(--risk-high-color);
}
.counter-tile.risk-medium {
  background: var(--risk-medium-bg);
  color: var(--risk-medium-color);
}
.counter-tile.risk-low {
  background: var(--risk-low-bg);
  color: var(--risk-low-color);
}
.counter-tile.risk-info {
  background: var(--risk-info-bg);
  color: var(--risk-info-color);
}

.filters-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.filter-select {
  width: 118px;
}

.filter-search {
  flex: 1;
  min-width: 160px;
}

.findings-list-scroll {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-right: 4px;
}

.finding-card-item {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
  background: var(--td-bg-color-container);
  cursor: pointer;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}

.finding-card-item:hover {
  border-color: var(--td-brand-color-hover);
}

.finding-card-item.active {
  border-color: var(--td-brand-color);
  box-shadow: 0 0 0 1px var(--td-brand-color);
}

.finding-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.finding-badges {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.rule-id-badge {
  color: var(--td-text-color-secondary);
}

.finding-title {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
}

.finding-detail {
  margin: 0;
  font-size: 13px;
  color: var(--td-text-color-secondary);
  line-height: 1.55;
}

.finding-box {
  padding: 8px 10px;
  border-radius: 4px;
  font-size: 12px;
  line-height: 1.5;
}

.finding-box strong {
  display: block;
  margin-bottom: 2px;
}

.finding-box p {
  margin: 0;
  white-space: pre-wrap;
}

.suggestion-box {
  background: var(--td-bg-color-secondarycontainer);
  border-left: 3px solid var(--td-brand-color);
}

.rewrite-box {
  background: var(--diff-add-bg);
  color: var(--diff-add-color);
  border-left: 3px solid #16a34a;
}

.finding-quote {
  margin: 0;
  padding: 6px 10px;
  border-left: 3px solid var(--td-warning-color);
  background: var(--td-bg-color-secondarycontainer);
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.legal-basis-block {
  padding: 8px 10px;
  border-radius: 4px;
  background: var(--td-bg-color-secondarycontainer);
  font-size: 12px;
}

.basis-row {
  margin-top: 6px;
}

.basis-row p {
  margin: 2px 0 0;
  color: var(--td-text-color-secondary);
}

.finding-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding-top: 4px;
}

.manual-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

@media (max-width: 1180px) {
  .findings-summary-panel {
    grid-template-columns: 1fr;
  }

  .summary-counters {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (max-width: 860px) {
  .findings-workspace-card {
    height: auto;
    min-height: 400px;
  }
}

@media (max-width: 560px) {
  .summary-counters {
    grid-template-columns: repeat(2, 1fr);
  }
}
</style>

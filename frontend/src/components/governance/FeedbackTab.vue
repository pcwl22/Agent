<template>
  <div class="governance-tab-stack">
    <div class="section-header-bar">
      <div>
        <strong>人工反馈沉淀</strong>
        <small>将报告中的确认与误报结论沉淀为真实样本或规则候选，闭环提升检测精度。</small>
      </div>
      <t-button variant="outline" size="small" @click="gov.loadFeedback()">
        <template #icon><RefreshIcon /></template>
        刷新
      </t-button>
    </div>

    <t-alert v-if="gov.feedbackNotice" theme="success" :message="gov.feedbackNotice" />
    <t-alert v-if="gov.feedbackError" theme="error" :message="gov.feedbackError" />

    <div v-if="gov.feedbackSummary" class="feedback-kpi-grid">
      <t-card size="small" :bordered="true">
        <span class="kpi-label">报告与发现总量</span>
        <strong class="kpi-num">{{ gov.feedbackSummary.findings }}</strong>
        <small class="kpi-sub">覆盖 {{ gov.feedbackSummary.reports }} 份审查报告</small>
      </t-card>
      <t-card size="small" :bordered="true">
        <span class="kpi-label">待人工复核</span>
        <strong class="kpi-num">{{ gov.feedbackSummary.pending }}</strong>
        <small class="kpi-sub">需继续沉淀的人工判断</small>
      </t-card>
      <t-card size="small" :bordered="true">
        <span class="kpi-label">复核分布（修改 / 确认 / 误报）</span>
        <strong class="kpi-num">
          {{ gov.feedbackSummary.resolved }} / {{ gov.feedbackSummary.confirmed }} / {{ gov.feedbackSummary.dismissed }}
        </strong>
        <small class="kpi-sub">累计人工处置结果</small>
      </t-card>
      <t-card size="small" :bordered="true">
        <span class="kpi-label">规则维度反馈</span>
        <strong class="kpi-num">{{ gov.feedbackSummary.rule_total }}</strong>
        <small class="kpi-sub">确认 {{ gov.feedbackSummary.rule_confirmed }} / 误报 {{ gov.feedbackSummary.rule_dismissed }}</small>
      </t-card>
    </div>

    <div v-if="gov.improvements.length" class="improvements-grid">
      <t-card
        v-for="item in gov.improvements.slice(0, 8)"
        :key="item.rule_id"
        size="small"
        :bordered="true"
      >
        <template #header>
          <div class="imp-head">
            <div>
              <strong>{{ item.title }}</strong>
              <small>{{ ruleLabel(item.rule_id) }} · 样本 {{ item.total }} · 待审 {{ item.pending }}</small>
            </div>
            <t-tag
              size="small"
              :theme="item.priority === 'high' ? 'danger' : item.priority === 'medium' ? 'warning' : 'default'"
              variant="light"
            >
              {{ priorityLabel[item.priority] }}
            </t-tag>
          </div>
        </template>

        <div class="imp-body">
          <div class="imp-rates">
            <t-tag size="small" variant="outline">{{ actionLabel[item.action] }}</t-tag>
            <small>确认 {{ item.confirmed }} / 误报 {{ item.dismissed }}</small>
          </div>

          <div class="rate-bar">
            <div
              class="rate-confirmed"
              :style="{ width: `${Math.max(item.confirmed_rate * 100, item.confirmed ? 6 : 0)}%` }"
            />
            <div
              class="rate-dismissed"
              :style="{ width: `${Math.max(item.dismissed_rate * 100, item.dismissed ? 6 : 0)}%` }"
            />
          </div>

          <p class="imp-rec">{{ item.recommendation }}</p>

          <div class="imp-actions">
            <t-button
              size="small"
              variant="outline"
              :disabled="!gov.evaluationCanWrite || gov.feedbackBusyId === item.rule_id || !canConvert(item)"
              @click="gov.convertFeedbackToSample(item.rule_id)"
            >
              转真实样本
            </t-button>
            <t-button
              size="small"
              theme="primary"
              variant="outline"
              :disabled="!gov.evaluationCanWrite || gov.feedbackBusyId === item.rule_id"
              @click="gov.convertFeedbackToCandidate(item.rule_id)"
            >
              转规则候选
            </t-button>
          </div>
        </div>
      </t-card>
    </div>
    <t-empty v-else description="暂无可沉淀的规则反馈，请先在工作台报告中确认或标记误报。" />
  </div>
</template>

<script setup lang="ts">
import { onMounted } from "vue";
import { RefreshIcon } from "tdesign-icons-vue-next";
import { useGovernanceStore } from "@/stores/governance";
import type { RuleImprovementItem } from "@/types";
import { ruleDisplayId } from "@/utils/ruleDisplay";

const gov = useGovernanceStore();

const priorityLabel: Record<RuleImprovementItem["priority"], string> = {
  high: "高优先级",
  medium: "中优先级",
  low: "低优先级",
};

const actionLabel: Record<RuleImprovementItem["action"], string> = {
  narrow: "收窄误报",
  promote: "沉淀样本",
  review: "集中审查",
  observe: "继续观察",
};

function ruleLabel(ruleId: string): string {
  const rule = gov.rules.find((r) => r.id === ruleId);
  return rule ? ruleDisplayId(rule) : ruleId;
}

function canConvert(item: RuleImprovementItem): boolean {
  return item.action === "narrow" ? item.dismissed > 0 : item.confirmed > 0;
}

onMounted(() => {
  void gov.loadFeedback();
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

.feedback-kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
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
  font-size: 20px;
}

.kpi-sub {
  font-size: 12px;
  color: var(--td-text-color-placeholder);
}

.improvements-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 12px;
}

.imp-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  width: 100%;
  gap: 8px;
}

.imp-head small {
  display: block;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.imp-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.imp-rates {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.rate-bar {
  display: flex;
  height: 6px;
  border-radius: 999px;
  overflow: hidden;
  background: var(--td-bg-color-secondarycontainer);
}

.rate-confirmed {
  background: #16a34a;
}

.rate-dismissed {
  background: #d54941;
}

.imp-rec {
  margin: 0;
  font-size: 13px;
  color: var(--td-text-color-primary);
}

.imp-actions {
  display: flex;
  gap: 8px;
}
</style>

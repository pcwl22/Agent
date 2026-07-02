<!--
  frontend/src/components/FindingsPane.vue
  Component purpose: UI module for the contract review platform. Keep props and emits explicit.
-->
<template>
  <article class="findings-pane">
    <div class="pane-head">
      <div>
        <h3>审查发现</h3>
        <p>{{ findings.length }} / {{ totalFindings }} 项正在显示</p>
      </div>
      <span>人工复核</span>
    </div>

    <div class="filters">
      <label>
        风险等级
        <select :value="riskFilter" @change="onRiskFilterChange">
          <option v-for="option in riskOptions" :key="option.value" :value="option.value">
            {{ option.label }}
          </option>
        </select>
      </label>
      <label>
        复核状态
        <select :value="statusFilter" @change="onStatusFilterChange">
          <option v-for="option in statusOptions" :key="option.value" :value="option.value">
            {{ option.label }}
          </option>
        </select>
      </label>
    </div>

    <div class="finding-list">
      <details
        v-for="finding in findings"
        :key="finding.id"
        :class="['finding-card', { active: activeFindingId === finding.id }]"
        tabindex="0"
        @click="selectFinding(finding.id)"
        @keydown.enter="selectFinding(finding.id)"
        @keydown.space.prevent="selectFinding(finding.id)"
      >
        <summary class="finding-summary">
          <div class="finding-title">
            <span :class="['risk-dot', finding.risk_level]"></span>
            <div>
              <strong>{{ finding.title }}</strong>
              <small>{{ riskLabel[finding.risk_level] }} · {{ statusLabel[finding.review_status] }}</small>
            </div>
          </div>
          <span class="finding-toggle-label"></span>
        </summary>

        <div class="finding-body">
          <p>{{ finding.detail }}</p>
          <p class="suggestion">{{ finding.suggestion }}</p>
          <div v-if="rewriteSuggestion(finding)" class="rewrite-panel">
            <strong>整改建议文本</strong>
            <p>{{ rewriteSuggestion(finding) }}</p>
          </div>
          <details v-if="aggregatedFindings(finding).length" class="aggregated-panel">
            <summary>同条款相关发现 {{ aggregatedFindings(finding).length }} 项</summary>
            <article v-for="item in aggregatedFindings(finding)" :key="item.title" class="aggregated-item">
              <strong>{{ item.title }}</strong>
              <p>{{ item.detail }}</p>
              <small v-if="item.rewrite_suggestion">{{ item.rewrite_suggestion }}</small>
            </article>
          </details>
          <div v-if="finding.finding_type === 'span_evidence'" class="span-quality-panel">
            <span>类别：{{ finding.metadata?.span_category ?? finding.evidence.rule_id }}</span>
            <span>置信度：{{ formatConfidence(finding.metadata?.confidence) }}</span>
            <span>范围：{{ finding.metadata?.answer_start ?? "-" }} - {{ finding.metadata?.answer_end ?? "-" }}</span>
          </div>
          <blockquote v-if="finding.evidence.quote">{{ finding.evidence.quote }}</blockquote>
          <small v-if="finding.evidence.reference" class="reference">依据：{{ finding.evidence.reference }}</small>

          <div v-if="editingFindingId === finding.id" class="clause-edit-panel" @click.stop>
            <label>
              修改合同内容
              <textarea v-model="draftText" rows="8"></textarea>
            </label>
            <div class="inline-actions">
              <button class="primary-button" type="button" :disabled="!draftText.trim()" @click="saveClauseEdit(finding)">
                保存修改
              </button>
              <button class="ghost-button" type="button" @click="cancelEdit">取消</button>
            </div>
          </div>

          <div class="review-actions">
            <button type="button" @click.stop="selectFinding(finding.id)">定位原文</button>
            <button @click.stop="startEdit(finding)">修改</button>
            <button @click.stop="$emit('setStatus', finding.id, 'dismissed')">忽略</button>
          </div>
        </div>
      </details>

      <section v-if="!findings.length" class="empty-results">当前筛选条件下暂无发现。</section>
    </div>
  </article>
</template>

<script setup lang="ts">
import { ref } from "vue";
import { riskLabel, riskOptions, statusLabel, statusOptions } from "../labels";
import type { Clause, Finding, ReviewStatus, RiskLevel } from "../types";

const props = defineProps<{
  findings: Finding[];
  totalFindings: number;
  riskFilter: RiskLevel | "all";
  statusFilter: ReviewStatus | "all";
  activeFindingId: string | null;
  clauses: Clause[];
}>();

const emit = defineEmits<{
  "update:riskFilter": [value: RiskLevel | "all"];
  "update:statusFilter": [value: ReviewStatus | "all"];
  selectFinding: [findingId: string];
  setStatus: [findingId: string, status: ReviewStatus];
  modifyClause: [findingId: string, clauseId: string, text: string];
}>();

const editingFindingId = ref<string | null>(null);
const draftText = ref("");

function onRiskFilterChange(event: Event) {
  emit("update:riskFilter", (event.target as HTMLSelectElement).value as RiskLevel | "all");
}

function onStatusFilterChange(event: Event) {
  emit("update:statusFilter", (event.target as HTMLSelectElement).value as ReviewStatus | "all");
}

function formatConfidence(value: unknown): string {
  return typeof value === "number" ? `${Math.round(value * 100)}%` : "-";
}

function selectFinding(findingId: string) {
  emit("selectFinding", findingId);
}

function startEdit(finding: Finding) {
  const clause = finding.clause_id ? props.clauses.find((item) => item.id === finding.clause_id) : null;
  editingFindingId.value = finding.id;
  draftText.value = clause?.text || rewriteSuggestion(finding) || finding.suggestion || finding.evidence.quote || "";
}

function cancelEdit() {
  editingFindingId.value = null;
  draftText.value = "";
}

function saveClauseEdit(finding: Finding) {
  if (!draftText.value.trim()) return;
  emit("modifyClause", finding.id, finding.clause_id ?? "__append__", draftText.value);
  cancelEdit();
}

function rewriteSuggestion(finding: Finding): string {
  const value = finding.metadata?.rewrite_suggestion;
  return typeof value === "string" ? value : "";
}

function aggregatedFindings(finding: Finding): Array<Record<string, string>> {
  const value = finding.metadata?.aggregated_findings;
  return Array.isArray(value) ? value.filter((item): item is Record<string, string> => typeof item === "object") : [];
}
</script>

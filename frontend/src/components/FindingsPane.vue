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
      <span>人工审查</span>
    </div>

    <div class="filters">
      <div class="filter-field">
        <label for="finding-risk-filter">风险等级</label>
        <select id="finding-risk-filter" aria-label="风险等级" :value="riskFilter" @change="onRiskFilterChange">
          <option v-for="option in riskOptions" :key="option.value" :value="option.value">
            {{ option.label }}
          </option>
        </select>
      </div>
      <div class="filter-field">
        <label for="finding-status-filter">审查状态</label>
        <select id="finding-status-filter" aria-label="审查状态" :value="statusFilter" @change="onStatusFilterChange">
          <option v-for="option in statusOptions" :key="option.value" :value="option.value">
            {{ option.label }}
          </option>
        </select>
      </div>
    </div>
    <p class="filter-hint">风险等级和审查状态会同时筛选右侧补充发现与左侧原文下方的审查发现。</p>

    <details class="manual-finding-panel">
      <summary>
        <span>补充发现</span>
        <small>人工记录机器未识别出的风险</small>
      </summary>
      <div class="manual-finding-form" @click.stop>
        <div class="form-grid two">
          <label>
            风险等级
            <select v-model="manualRiskLevel">
              <option value="high">高危</option>
              <option value="medium">中危</option>
              <option value="low">低危</option>
              <option value="info">提示</option>
            </select>
          </label>
          <label>
            发现类型
            <select v-model="manualFindingType">
              <option value="risky_clause">风险条款</option>
              <option value="missing_clause">缺失条款</option>
              <option value="ambiguous">表述模糊</option>
              <option value="unfavorable">对我方不利</option>
              <option value="compliance">合规问题</option>
            </select>
          </label>
        </div>
        <label>
          标题
          <input v-model="manualTitle" placeholder="例如：人工补充付款暂停风险" />
        </label>
        <label>
          问题说明
          <textarea v-model="manualDetail" rows="3" placeholder="说明机器未识别出的风险点。"></textarea>
        </label>
        <label>
          修改建议
          <textarea v-model="manualSuggestion" rows="3" placeholder="给出建议条款或处理方向。"></textarea>
        </label>
        <div class="form-grid two">
          <label>
            关联条款
            <select v-model="manualClauseId">
              <option value="">不关联条款</option>
              <option v-for="clause in clauses" :key="clause.id" :value="clause.id">
                {{ clauseOptionText(clause) }}
              </option>
            </select>
          </label>
          <label>
            审查状态
            <select v-model="manualStatus">
              <option value="confirmed">确认</option>
              <option value="pending">待审查</option>
              <option value="resolved">修改</option>
              <option value="dismissed">误报</option>
            </select>
          </label>
        </div>
        <label>
          原文摘录
          <textarea v-model="manualQuote" rows="2" placeholder="可选，填写支撑该发现的合同原文。"></textarea>
        </label>
        <div class="inline-actions">
          <button class="primary-button" type="button" :disabled="!canSubmitManualFinding" @click="submitManualFinding">
            添加发现
          </button>
          <button class="ghost-button" type="button" @click="resetManualFinding">清空</button>
        </div>
      </div>
    </details>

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
              <div class="finding-title-line">
                <strong>{{ finding.title }}</strong>
                <span :class="['status-chip', finding.review_status]">{{ statusLabel[finding.review_status] }}</span>
              </div>
              <div class="finding-meta-line">
                <span :class="['risk-chip', finding.risk_level]">{{ riskLabel[finding.risk_level] }}</span>
                <span>{{ findingTypeText(finding.finding_type) }}</span>
                <span>{{ sourceText(finding.evidence.source_type) }}</span>
                <span>{{ shortClauseText(finding.clause_id) }}</span>
              </div>
            </div>
          </div>
          <span class="finding-toggle-label"></span>
        </summary>

        <div class="finding-body">
          <section class="finding-section">
            <strong>问题说明</strong>
            <p>{{ finding.detail }}</p>
          </section>
          <section v-if="finding.suggestion" class="finding-section suggestion-section">
            <strong>处理建议</strong>
            <p>{{ finding.suggestion }}</p>
          </section>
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
          <LegalBasisList :basis="finding.legal_basis" />
          <div v-if="finding.evidence.reference || finding.evidence.rule_id" class="evidence-line">
            <span v-if="finding.evidence.reference">依据：{{ finding.evidence.reference }}</span>
            <span v-if="finding.evidence.rule_id">规则：{{ finding.evidence.rule_id }}</span>
          </div>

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
            <button
              type="button"
              :class="{ active: editingFindingId === finding.id || finding.review_status === 'resolved' }"
              @click.stop="startEdit(finding)"
            >
              修改
            </button>
            <button
              type="button"
              :class="{ active: finding.review_status === 'confirmed' }"
              @click.stop="setFindingStatus(finding, 'confirmed')"
            >
              确认
            </button>
            <button
              type="button"
              :class="{ active: finding.review_status === 'dismissed' }"
              @click.stop="setFindingStatus(finding, 'dismissed')"
            >
              误报
            </button>
          </div>
        </div>
      </details>

      <section v-if="!findings.length" class="empty-results">当前筛选条件下暂无发现。</section>
    </div>
  </article>
</template>

<script setup lang="ts">
import LegalBasisList from "./LegalBasisList.vue";
import { computed, ref } from "vue";
import { riskLabel, riskOptions, sourceText, statusLabel, statusOptions } from "../labels";
import type { Clause, Finding, ManualFindingPayload, ReviewStatus, RiskLevel } from "../types";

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
  modifyClause: [
    findingId: string,
    clauseId: string,
    text: string,
    complete: (success: boolean) => void,
  ];
  addFinding: [payload: ManualFindingPayload, complete: (success: boolean) => void];
}>();

const editingFindingId = ref<string | null>(null);
const draftText = ref("");
const manualTitle = ref("");
const manualDetail = ref("");
const manualSuggestion = ref("");
const manualQuote = ref("");
const manualClauseId = ref("");
const manualRiskLevel = ref<RiskLevel>("medium");
const manualFindingType = ref("risky_clause");
const manualStatus = ref<ReviewStatus>("confirmed");
const canSubmitManualFinding = computed(() =>
  manualTitle.value.trim().length > 0 && manualDetail.value.trim().length > 0,
);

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

function setFindingStatus(finding: Finding, status: ReviewStatus) {
  emit("selectFinding", finding.id);
  emit("setStatus", finding.id, status);
}

function saveClauseEdit(finding: Finding) {
  if (!draftText.value.trim()) return;
  emit(
    "modifyClause",
    finding.id,
    finding.clause_id ?? "__append__",
    draftText.value,
    (success) => {
      if (success) cancelEdit();
    },
  );
}

function submitManualFinding() {
  if (!canSubmitManualFinding.value) return;
  emit(
    "addFinding",
    {
      title: manualTitle.value.trim(),
      detail: manualDetail.value.trim(),
      suggestion: manualSuggestion.value.trim(),
      risk_level: manualRiskLevel.value,
      finding_type: manualFindingType.value,
      clause_id: manualClauseId.value || null,
      quote: manualQuote.value.trim() || null,
      review_status: manualStatus.value,
    },
    (success) => {
      if (success) resetManualFinding();
    },
  );
}

function resetManualFinding() {
  manualTitle.value = "";
  manualDetail.value = "";
  manualSuggestion.value = "";
  manualQuote.value = "";
  manualClauseId.value = "";
  manualRiskLevel.value = "medium";
  manualFindingType.value = "risky_clause";
  manualStatus.value = "confirmed";
}

function clauseOptionText(clause: Clause): string {
  const text = clause.text.replace(/\s+/g, " ").trim();
  return `${clause.id} · ${text.length > 34 ? `${text.slice(0, 34)}...` : text}`;
}

function shortClauseText(clauseId: string | null | undefined): string {
  return clauseId ? `条款 ${clauseId}` : "未关联条款";
}

function findingTypeText(type: string): string {
  const labels: Record<string, string> = {
    risky_clause: "风险条款",
    missing_clause: "缺失条款",
    ambiguous: "表述模糊",
    unfavorable: "对我方不利",
    compliance: "合规问题",
    span_evidence: "证据片段",
  };
  return labels[type] ?? type;
}

function rewriteSuggestion(finding: Finding): string {
  const value = finding.metadata?.rewrite_suggestion;
  return typeof value === "string" ? value : "";
}

function aggregatedFindings(finding: Finding): Array<Record<string, string>> {
  const value = finding.metadata?.aggregated_findings;
  // typeof null === "object",必须显式排除 null,否则模板访问 item.title 会崩溃且无兜底。
  return Array.isArray(value)
    ? value.filter((item): item is Record<string, string> => item !== null && typeof item === "object")
    : [];
}
</script>

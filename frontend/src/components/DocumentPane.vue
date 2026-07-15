<!--
  frontend/src/components/DocumentPane.vue
  Component purpose: UI module for the contract review platform. Keep props and emits explicit.
-->
<template>
  <article class="document-pane">
    <div class="pane-head">
      <div>
        <h3>合同原文</h3>
        <p>按关联最高风险着色，便于快速定位上下文。</p>
      </div>
      <span>{{ report.clauses.length }} 条</span>
    </div>

    <div class="document">
      <section
        v-for="clause in report.clauses"
        :key="clause.id"
        :ref="(el) => setClauseRef(clause.id, el)"
        :class="[
          'clause',
          clauseRisk[clause.id] ? `mark-${clauseRisk[clause.id]}` : '',
          targetClauseId() === clause.id ? 'active-clause' : '',
        ]"
      >
        <strong v-if="clause.heading">{{ clause.heading }}</strong>
        <p>
          <template v-for="(part, index) in highlightedParts(clause.text)" :key="`${clause.id}-${index}`">
            <mark v-if="part.hit" class="span-highlight">{{ part.text }}</mark>
            <template v-else>{{ part.text }}</template>
          </template>
        </p>

        <details v-if="clauseFindings[clause.id]?.length" class="clause-rule-hits">
          <summary>
            <span>审查发现 {{ clauseFindings[clause.id].length }} 项</span>
            <small>默认收起，点击展开</small>
          </summary>
          <article
            v-for="finding in clauseFindings[clause.id]"
            :key="finding.id"
            :class="['clause-rule-item', { active: activeFindingId === finding.id }]"
            @click.stop="$emit('selectFinding', finding.id)"
          >
            <div class="clause-rule-head">
              <span :class="['risk-dot', finding.risk_level]"></span>
              <strong>{{ finding.title }}</strong>
              <span :class="['status-chip', finding.review_status]">{{ statusLabel[finding.review_status] }}</span>
              <span :class="['risk-chip', finding.risk_level]">{{ riskLabel[finding.risk_level] }}</span>
              <span class="source-chip">{{ sourceText(finding.evidence.source_type) }}</span>
            </div>
            <section class="clause-finding-section">
              <strong>问题说明</strong>
              <p>{{ finding.detail }}</p>
            </section>
            <section v-if="finding.suggestion" class="clause-finding-section suggestion">
              <strong>处理建议</strong>
              <p>{{ finding.suggestion }}</p>
            </section>
            <section v-if="rewriteSuggestion(finding)" class="clause-finding-section rewrite">
              <strong>整改建议文本</strong>
              <p>{{ rewriteSuggestion(finding) }}</p>
            </section>
            <section
              v-if="finding.evidence.quote || finding.evidence.reference || finding.evidence.rule_id"
              class="clause-finding-section evidence"
            >
              <strong>依据</strong>
              <blockquote v-if="finding.evidence.quote">{{ finding.evidence.quote }}</blockquote>
              <div v-if="finding.evidence.reference || finding.evidence.rule_id" class="clause-rule-meta">
                <span v-if="finding.evidence.reference">{{ finding.evidence.reference }}</span>
                <span v-if="finding.evidence.rule_id">规则：{{ finding.evidence.rule_id }}</span>
              </div>
            </section>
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
          </article>
        </details>
      </section>
    </div>
  </article>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { riskLabel, sourceText, statusLabel } from "../labels";
import { isClauseAnchoredFinding } from "../utils";
import type { Finding, ReviewReport, ReviewStatus, RiskLevel } from "../types";

const props = defineProps<{
  report: ReviewReport;
  clauseRisk: Record<string, RiskLevel>;
  activeFindingId: string | null;
  focusToken: number;
  riskFilter: RiskLevel | "all";
  statusFilter: ReviewStatus | "all";
}>();

const emit = defineEmits<{
  selectFinding: [findingId: string];
  setStatus: [findingId: string, status: ReviewStatus];
  modifyClause: [
    findingId: string,
    clauseId: string,
    text: string,
    complete: (success: boolean) => void,
  ];
}>();

const clauseRefs = ref<Record<string, Element>>({});
const editingFindingId = ref<string | null>(null);
const draftText = ref("");
const activeFinding = computed<Finding | null>(
  () => props.report.findings.find((finding) => finding.id === props.activeFindingId) ?? null,
);

const clauseFindings = computed<Record<string, Finding[]>>(() => {
  const grouped: Record<string, Finding[]> = {};
  for (const finding of props.report.findings) {
    if (!isClauseAnchoredFinding(finding) || !finding.clause_id) continue;
    if (props.riskFilter !== "all" && finding.risk_level !== props.riskFilter) continue;
    if (props.statusFilter !== "all" && finding.review_status !== props.statusFilter) continue;
    (grouped[finding.clause_id] ??= []).push(finding);
  }
  return grouped;
});

function rewriteSuggestion(finding: Finding): string {
  const value = finding.metadata?.rewrite_suggestion;
  return typeof value === "string" ? value : "";
}

function startEdit(finding: Finding) {
  const clause = finding.clause_id ? props.report.clauses.find((item) => item.id === finding.clause_id) : null;
  editingFindingId.value = finding.id;
  draftText.value = clause?.text || rewriteSuggestion(finding) || finding.suggestion || finding.evidence.quote || "";
  emit("selectFinding", finding.id);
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

function setClauseRef(clauseId: string, el: Element | { $el?: Element } | null) {
  if (el instanceof Element) {
    clauseRefs.value[clauseId] = el;
  } else if (el?.$el instanceof Element) {
    clauseRefs.value[clauseId] = el.$el;
  }
}

function highlightedParts(text: string): Array<{ text: string; hit: boolean }> {
  const quote = activeFinding.value?.evidence.quote?.trim();
  if (!quote) return [{ text, hit: false }];
  const index = text.indexOf(quote);
  if (index < 0) return [{ text, hit: false }];
  return [
    { text: text.slice(0, index), hit: false },
    { text: text.slice(index, index + quote.length), hit: true },
    { text: text.slice(index + quote.length), hit: false },
  ].filter((part) => part.text.length > 0);
}

function targetClauseId(): string | null {
  const finding = activeFinding.value;
  if (!finding) return null;
  if (finding.clause_id) return finding.clause_id;
  const quote = finding.evidence.quote?.trim();
  if (!quote) return null;
  return props.report.clauses.find((clause) => clause.text.includes(quote))?.id ?? null;
}

watch(
  () => [props.activeFindingId, props.focusToken],
  async () => {
    await nextTick();
    const clauseId = targetClauseId();
    if (!clauseId) return;
    clauseRefs.value[clauseId]?.scrollIntoView({ behavior: "smooth", block: "center" });
  },
);
</script>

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
          </article>
        </details>
      </section>
    </div>
  </article>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { riskLabel } from "../labels";
import { isClauseAnchoredFinding } from "../utils";
import type { Finding, ReviewReport, RiskLevel } from "../types";

const props = defineProps<{
  report: ReviewReport;
  clauseRisk: Record<string, RiskLevel>;
  activeFindingId: string | null;
  focusToken: number;
}>();

defineEmits<{
  selectFinding: [findingId: string];
}>();

const clauseRefs = ref<Record<string, Element>>({});
const activeFinding = computed<Finding | null>(
  () => props.report.findings.find((finding) => finding.id === props.activeFindingId) ?? null,
);

const clauseFindings = computed<Record<string, Finding[]>>(() => {
  const grouped: Record<string, Finding[]> = {};
  for (const finding of props.report.findings) {
    if (!isClauseAnchoredFinding(finding) || !finding.clause_id) continue;
    (grouped[finding.clause_id] ??= []).push(finding);
  }
  return grouped;
});

function sourceText(sourceType: string): string {
  const labels: Record<string, string> = {
    rule: "规则命中",
    llm: "AI 判断",
    span: "Span 证据",
    hybrid: "规则+AI",
  };
  return labels[sourceType] ?? sourceType;
}

function rewriteSuggestion(finding: Finding): string {
  const value = finding.metadata?.rewrite_suggestion;
  return typeof value === "string" ? value : "";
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

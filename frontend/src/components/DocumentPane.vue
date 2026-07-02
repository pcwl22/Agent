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
      </section>
    </div>
  </article>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import type { Finding, ReviewReport, RiskLevel } from "../types";

const props = defineProps<{
  report: ReviewReport;
  clauseRisk: Record<string, RiskLevel>;
  activeFindingId: string | null;
  focusToken: number;
}>();

const clauseRefs = ref<Record<string, Element>>({});
const activeFinding = computed<Finding | null>(
  () => props.report.findings.find((finding) => finding.id === props.activeFindingId) ?? null,
);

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

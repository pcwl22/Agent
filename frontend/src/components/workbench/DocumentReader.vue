<template>
  <t-card :bordered="true" class="document-reader-card">
    <template #header>
      <div class="reader-head">
        <div>
          <h3>合同原文阅读器</h3>
          <small>按最高关联风险着色，点击高亮或条款芯片即可与右侧联动定位</small>
        </div>
        <div class="reader-head-actions">
          <t-button variant="text" size="small" @click="showOutline = !showOutline">
            {{ showOutline ? "隐藏大纲" : "条款大纲" }}
          </t-button>
          <t-tag variant="light" size="small">{{ report.clauses.length }} 条</t-tag>
        </div>
      </div>
    </template>

    <div class="reader-body-layout" :class="{ 'with-outline': showOutline }">
      <aside v-if="showOutline" class="clause-outline-nav" aria-label="条款大纲目录">
        <div class="outline-title">条款导航</div>
        <button
          v-for="clause in report.clauses"
          :key="`nav-${clause.id}`"
          type="button"
          class="outline-item"
          :class="{ active: targetClauseId === clause.id }"
          @click="scrollToClause(clause.id)"
        >
          <span
            class="outline-dot"
            :class="clauseRisk[clause.id] ? `dot-${clauseRisk[clause.id]}` : ''"
          />
          <span class="outline-label">{{ clause.heading || `第 ${clause.index + 1} 段` }}</span>
        </button>
      </aside>

      <div class="clauses-scroll-area">
        <article
          v-for="clause in report.clauses"
          :key="clause.id"
          :ref="(el) => setClauseRef(clause.id, el)"
          class="clause-block"
          :class="[
            clauseRisk[clause.id] ? `risk-border-${clauseRisk[clause.id]}` : '',
            targetClauseId === clause.id ? 'active-clause clause-focus-pulse' : '',
          ]"
        >
          <div class="clause-header">
            <strong v-if="clause.heading" class="clause-heading">{{ clause.heading }}</strong>
            <span v-else class="clause-index-label">条款 #{{ clause.index + 1 }}</span>

            <div class="clause-hit-chips">
              <t-tag
                v-for="finding in clauseFindingsMap[clause.id] ?? []"
                :key="`chip-${finding.id}`"
                size="small"
                :theme="riskTagTheme[finding.risk_level]"
                :variant="activeFindingId === finding.id ? 'dark' : 'light'"
                class="clickable-chip"
                @click="$emit('selectFinding', finding.id)"
              >
                {{ riskLabel[finding.risk_level] }} · {{ finding.title }}
              </t-tag>
            </div>
          </div>

          <p class="clause-text">
            <template v-for="(part, idx) in highlightedParts(clause.text)" :key="`${clause.id}-${idx}`">
              <mark v-if="part.hit" class="span-highlight">{{ part.text }}</mark>
              <template v-else>{{ part.text }}</template>
            </template>
          </p>
        </article>
      </div>
    </div>
  </t-card>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import type { Finding, ReviewReport, ReviewStatus, RiskLevel } from "@/types";
import { isClauseAnchoredFinding } from "@/utils/findings";
import { riskLabel, riskTagTheme } from "@/utils/labels";
import { splitHighlightParts } from "@/utils/textHighlight";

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
}>();

const showOutline = ref(typeof window === "undefined" ? true : window.innerWidth >= 1240);
const clauseRefs = ref<Record<string, Element>>({});

const activeFinding = computed<Finding | null>(
  () => props.report.findings.find((finding) => finding.id === props.activeFindingId) ?? null,
);

const targetClauseId = computed<string | null>(() => {
  const finding = activeFinding.value;
  if (!finding) return null;
  if (finding.clause_id) return finding.clause_id;
  const quote = finding.evidence.quote?.trim();
  if (!quote) return null;
  return props.report.clauses.find((clause) => clause.text.includes(quote))?.id ?? null;
});

const clauseFindingsMap = computed<Record<string, Finding[]>>(() => {
  const grouped: Record<string, Finding[]> = {};
  for (const finding of props.report.findings) {
    if (!isClauseAnchoredFinding(finding) || !finding.clause_id) continue;
    if (props.riskFilter !== "all" && finding.risk_level !== props.riskFilter) continue;
    if (props.statusFilter !== "all" && finding.review_status !== props.statusFilter) continue;
    (grouped[finding.clause_id] ??= []).push(finding);
  }
  return grouped;
});

function highlightedParts(text: string) {
  const quote = activeFinding.value?.evidence.quote?.trim();
  if (!quote) return [{ text, hit: false }];
  return splitHighlightParts(text, quote);
}

function setClauseRef(clauseId: string, el: unknown): void {
  if (el instanceof Element) {
    clauseRefs.value[clauseId] = el;
  } else if (el && typeof el === "object" && "$el" in el && (el as { $el?: unknown }).$el instanceof Element) {
    clauseRefs.value[clauseId] = (el as { $el: Element }).$el;
  }
}

function scrollToClause(clauseId: string): void {
  clauseRefs.value[clauseId]?.scrollIntoView({ behavior: "smooth", block: "center" });
  const firstFinding = clauseFindingsMap.value[clauseId]?.[0];
  if (firstFinding) {
    emit("selectFinding", firstFinding.id);
  }
}

watch(
  () => [props.activeFindingId, props.focusToken],
  async () => {
    await nextTick();
    if (!targetClauseId.value) return;
    clauseRefs.value[targetClauseId.value]?.scrollIntoView({ behavior: "smooth", block: "center" });
  },
);
</script>

<style scoped>
.document-reader-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: calc(100vh - 200px);
  min-height: 520px;
}

.document-reader-card :deep(.t-card__body) {
  flex: 1;
  min-height: 0;
  padding: 0;
  display: flex;
}

.reader-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  gap: 12px;
}

.reader-head h3 {
  margin: 0;
  font-size: 15px;
}

.reader-head small {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.reader-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.reader-body-layout {
  display: grid;
  grid-template-columns: 1fr;
  width: 100%;
  height: 100%;
  min-height: 0;
}

.reader-body-layout.with-outline {
  grid-template-columns: 164px minmax(0, 1fr);
}

.clause-outline-nav {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 10px;
  border-right: 1px solid var(--td-component-stroke);
  background: var(--td-bg-color-secondarycontainer);
  overflow-y: auto;
}

.outline-title {
  font-size: 11px;
  font-weight: 700;
  color: var(--td-text-color-secondary);
  padding: 0 6px 6px;
}

.outline-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--td-text-color-primary);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.outline-item:hover {
  background: var(--td-bg-color-container-hover);
}

.outline-item.active {
  background: var(--td-brand-color-light);
  color: var(--td-brand-color);
  font-weight: 600;
}

.outline-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--td-component-border);
  flex-shrink: 0;
}

.dot-high {
  background: var(--risk-high-color);
}
.dot-medium {
  background: var(--risk-medium-color);
}
.dot-low {
  background: var(--risk-low-color);
}

.outline-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.clauses-scroll-area {
  padding: 16px 20px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
  background: var(--app-paper-bg);
}

.clause-block {
  padding: 12px 14px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
  border-left: 4px solid var(--td-component-border);
  background: var(--td-bg-color-container);
  transition: border-color 0.2s ease, box-shadow 0.2s ease;
}

.risk-border-high {
  border-left-color: var(--risk-high-color);
  background: color-mix(in srgb, var(--risk-high-bg) 35%, var(--td-bg-color-container));
}

.risk-border-medium {
  border-left-color: var(--risk-medium-color);
  background: color-mix(in srgb, var(--risk-medium-bg) 35%, var(--td-bg-color-container));
}

.risk-border-low {
  border-left-color: var(--risk-low-color);
}

.clause-block.active-clause {
  border-color: var(--td-brand-color);
  box-shadow: 0 0 0 2px var(--clause-active-ring);
}

.clause-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 6px;
}

.clause-heading {
  font-size: 14px;
  color: var(--td-text-color-primary);
}

.clause-index-label {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.clause-hit-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.clickable-chip {
  cursor: pointer;
}

.clause-text {
  margin: 0;
  font-size: 14px;
  line-height: 1.8;
  white-space: pre-wrap;
  color: var(--td-text-color-primary);
}

@media (max-width: 860px) {
  .document-reader-card {
    height: auto;
    max-height: 60vh;
  }

  .reader-body-layout.with-outline {
    grid-template-columns: 1fr;
  }

  .clause-outline-nav {
    display: none;
  }
}
</style>

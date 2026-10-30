<!--
  Rules and model page.
  Orchestrates the rules workspace sections and owns cross-section loading;
  rendering lives in the focused components under rules/.
-->
<template>
  <section class="content-panel">
    <RuleLibrarySection
      v-if="activeSection === 'library'"
      :rule-access="ruleAccess"
      :rule-governance-title="ruleGovernanceTitle"
      :rule-governance-description="ruleGovernanceDescription"
      :break-glass-armed="breakGlassArmed"
      :scope-options="scopeOptions"
      :contract-type-classifications="contractTypeClassifications"
      :filtered-rules="filteredRules"
      :selected-rule="selectedRule"
      :rule-scope-filter="ruleScopeFilter"
      :rule-contract-type-filter="ruleContractTypeFilter"
      :contract-types="contractTypes"
      :rule-edit-error="ruleEditError"
      :pending-delete-rule-id="pendingDeleteRuleId"
      :rule-versions="ruleVersions"
      :rule-versions-has-more="ruleVersionsHasMore"
      :rule-versions-loading-more="ruleVersionsRequest.loadingMore"
      :latest-version-diff="latestVersionDiff"
      :rule-version-notice="ruleVersionNotice"
      :rule-version-error="ruleVersionError"
      :pending-delete-rule-version-id="pendingDeleteRuleVersionId"
      @refresh-rules="refreshRulesFromUi"
      @save-version="saveRuleVersion"
      @toggle-break-glass="toggleBreakGlass"
      @navigate-section="emit('navigate-rules-section', $event)"
      @update:rule-scope-filter="ruleScopeFilter = $event"
      @update:rule-contract-type-filter="ruleContractTypeFilter = $event"
      @select-rule="selectedRuleId = $event"
      @update-enabled="toggleSelectedRule"
      @update-risk-level="updateSelectedRule({ risk_level: $event })"
      @update-suggestion="updateSelectedRule({ suggestion: $event })"
      @update-contract-types="updateSelectedContractTypes"
      @update-patterns="updateSelectedPatterns"
      @update:pending-delete-rule-id="pendingDeleteRuleId = $event"
      @delete-rule="deleteSelectedRule"
      @refresh-versions="refreshRuleVersionsFromUi"
      @load-more-versions="loadMoreRuleVersionsFromUi"
      @rollback-version="rollbackRuleVersion"
      @delete-version="deleteRuleVersion"
      @update:pending-delete-version-id="pendingDeleteRuleVersionId = $event"
    />

    <RuleTestPage
      v-if="activeSection === 'test'"
      :contract-types="contractTypes"
      :rules="rules"
      @refresh-rules="refreshRulesFromUi"
    />

    <RuleCandidatesSection
      v-if="activeSection === 'candidates'"
      :candidates="ruleCandidates"
      :notice="candidateNotice"
      :error="candidateError"
      :busy-id="candidateBusyId"
      :can-write="evaluationCanWrite"
      :can-evaluate="ruleAccess.canEvaluateCandidate"
      :has-more="ruleCandidatesHasMore"
      :loading-more="ruleCandidatesRequest.loadingMore"
      @refresh="refreshRuleCandidatesFromUi"
      @load-more="loadMoreRuleCandidatesFromUi"
      @open-iteration="guideCandidateToIteration"
      @reject="rejectCandidate"
    />

    <EvaluationDashboardSection
      v-if="activeSection === 'evaluation'"
      :evaluation="evaluation"
      :refreshing="evaluationRefreshing"
      :notice="evaluationNotice"
      :error="evaluationError"
      :can-write="evaluationCanWrite"
      @refresh="loadEvaluation"
      @reset="resetEvaluationDashboard"
    />

    <RealSamplesSection
      v-if="activeSection === 'real-samples'"
      :can-write="evaluationCanWrite"
      :cards="realSampleCards"
      :summary="realSampleSummary"
      :error="realSampleError"
      :filtered-expected-rules="filteredExpectedRules"
      :rule-count="rules.length"
      :expected-rule-ids="expectedRuleIds"
      :must-not-hit-ids="mustNotHitIds"
      :name="realSampleName"
      :text="realSampleText"
      :perspective="realSamplePerspective"
      :perspective-options="samplePerspectiveOptions"
      :query="ruleQuery"
      :expected-open="expectedPanelOpen"
      :must-not-open="mustNotPanelOpen"
      :editing-id="editingRealSampleId"
      :pending-delete-id="pendingDeleteRealSampleId"
      :verify-busy-id="verifyBusyId"
      :can-verify="canVerifyRealSample"
      :requires-independent-verifier="requiresIndependentVerifier"
      :rule-label="ruleIdentifierText"
      :has-more="realSamplesHasMore"
      :loading-more="realSamplesRequest.loadingMore"
      @refresh="refreshRealSamplesFromUi"
      @save="saveRealSample"
      @reset="resetForm"
      @edit="editRealSample"
      @delete="deleteRealSample"
      @verify="verifyRealSample"
      @load-more="loadMoreRealSamplesFromUi"
      @update:name="realSampleName = $event"
      @update:text="realSampleText = $event"
      @update:perspective="realSamplePerspective = $event"
      @update:query="ruleQuery = $event"
      @update:expected-open="updateExpectedRulePanel"
      @update:must-not-open="updateMustNotRulePanel"
      @update:pending-delete-id="pendingDeleteRealSampleId = $event"
      @toggle-expected="toggleExpectedRule"
      @toggle-must-not="toggleMustNotRule"
    />

    <FeedbackSection
      v-if="activeSection === 'feedback'"
      :summary="feedbackSummary"
      :improvements="ruleImprovements"
      :notice="feedbackNotice"
      :error="feedbackError"
      :busy-id="feedbackBusyId"
      :can-write="evaluationCanWrite"
      :rule-label="ruleIdentifierText"
      @refresh="refreshFeedbackFromUi"
      @convert-sample="convertFeedbackToRealSample"
      @convert-candidate="convertFeedbackToCandidate"
    />

    <CoverageMatrixSection
      v-if="activeSection === 'coverage'"
      :rows="coverageRows"
      :refreshing="coverageRefreshing"
      :error="coverageError"
      :last-checked="coverageLastChecked"
      @refresh="refreshCoverageMatrix"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, inject, ref, watch, type ComputedRef } from "vue";

import type { ApiClient } from "../api";
import { runUiTask } from "../asyncTask";
import type {
  AuthMeResponse,
  FeedbackSummary,
  HealthResponse,
  RuleImprovementItem,
} from "../types";
import RuleTestPage from "./RuleTestPage.vue";
import CoverageMatrixSection from "./rules/CoverageMatrixSection.vue";
import EvaluationDashboardSection from "./rules/EvaluationDashboardSection.vue";
import FeedbackSection from "./rules/FeedbackSection.vue";
import RealSamplesSection from "./rules/RealSamplesSection.vue";
import RuleCandidatesSection from "./rules/RuleCandidatesSection.vue";
import RuleLibrarySection from "./rules/RuleLibrarySection.vue";
import {
  countCaseMatches,
  coverageCaseIds,
  coverageFeedbackStats,
  coverageLevel,
  coverageNextText,
  coveragePriority,
  coverageRuleMatches,
  coverageSourceText,
  coverageTopics,
} from "./rules/coverageMatrix";
import { useEvaluation } from "./rules/useEvaluation";
import { useRealSamples } from "./rules/useRealSamples";
import { useRuleCandidates } from "./rules/useRuleCandidates";
import { useRuleCatalog } from "./rules/useRuleCatalog";
import { useRuleLibrary } from "./rules/useRuleLibrary";

const props = defineProps<{
  health: HealthResponse | null;
  identity: AuthMeResponse | null;
  activeSection: "library" | "test" | "candidates" | "real-samples" | "feedback" | "coverage" | "evaluation";
  feedbackRefreshToken: number;
}>();

const emit = defineEmits<{
  "open-iteration": [iterationId: string];
  "navigate-rules-section": [section: "candidates" | "feedback"];
}>();

// Shared ApiClient provided by App.vue; requests use the browser session cookie.
const rulesClient = inject("apiClient") as ComputedRef<ApiClient>;
const identity = computed(() => props.identity);
const evaluationCanWrite = computed(() => props.identity?.capabilities.evaluation_write === true);

const catalog = useRuleCatalog(rulesClient);
const { rules, contractTypes, fetchContractTypes, ruleIdentifierText } = catalog;

const library = useRuleLibrary(rulesClient, catalog, identity);
const {
  selectedRuleId,
  pendingDeleteRuleId,
  ruleScopeFilter,
  ruleContractTypeFilter,
  ruleEditError,
  breakGlassArmed,
  ruleAccess,
  ruleGovernanceTitle,
  ruleGovernanceDescription,
  scopeOptions,
  filteredRules,
  selectedRule,
  contractTypeClassifications,
  ruleVersions,
  ruleVersionsHasMore,
  ruleVersionsRequest,
  latestVersionDiff,
  ruleVersionNotice,
  ruleVersionError,
  pendingDeleteRuleVersionId,
  loadRuleList,
  loadRules,
  refreshRulesFromUi,
  refreshRuleVersionsFromUi,
  loadMoreRuleVersionsFromUi,
  updateSelectedRule,
  toggleSelectedRule,
  updateSelectedPatterns,
  updateSelectedContractTypes,
  deleteSelectedRule,
  saveRuleVersion,
  rollbackRuleVersion,
  deleteRuleVersion,
  toggleBreakGlass,
  resetBreakGlass,
} = library;

const samples = useRealSamples(rulesClient, catalog, identity, evaluationCanWrite);
const {
  summary: realSampleSummary,
  realSamplesHasMore,
  realSamplesRequest,
  realSampleCards,
  filteredExpectedRules,
  realSampleName,
  realSampleText,
  realSamplePerspective,
  samplePerspectiveOptions,
  expectedRuleIds,
  mustNotHitIds,
  ruleQuery,
  expectedPanelOpen,
  mustNotPanelOpen,
  editingRealSampleId,
  pendingDeleteRealSampleId,
  verifyBusyId,
  error: realSampleError,
  loadRealSamples,
  saveRealSample,
  resetForm,
  editRealSample,
  deleteRealSample,
  updateExpectedRulePanel,
  updateMustNotRulePanel,
  canVerifyRealSample,
  requiresIndependentVerifier,
  verifyRealSample,
  toggleExpectedRule,
  toggleMustNotRule,
  refreshRealSamplesFromUi,
  loadMoreRealSamplesFromUi,
} = samples;

const {
  evaluation,
  evaluationRefreshing,
  evaluationNotice,
  evaluationError,
  loadEvaluation,
  resetEvaluationDashboard,
} = useEvaluation(rulesClient, evaluationCanWrite, async () => {
  await loadRealSamples();
  await loadFeedbackSummary();
});

const feedbackSummary = ref<FeedbackSummary | null>(null);
const ruleImprovements = ref<RuleImprovementItem[]>([]);
const {
  ruleCandidates,
  ruleCandidatesHasMore,
  ruleCandidatesRequest,
  candidateNotice,
  candidateError,
  candidateBusyId,
  loadRuleCandidates,
  refreshRuleCandidatesFromUi,
  loadMoreRuleCandidatesFromUi,
  guideCandidateToIteration,
  rejectCandidate,
} = useRuleCandidates(
  rulesClient,
  evaluationCanWrite,
  computed(() => ruleAccess.value.canEvaluateCandidate),
  (iterationId) => emit("open-iteration", iterationId),
);

const feedbackNotice = ref("");
const feedbackError = ref("");
const feedbackBusyId = ref<string | null>(null);
const coverageRefreshing = ref(false);
const coverageError = ref("");
const coverageLastChecked = ref("");

async function loadFeedbackSummary() {
  feedbackError.value = "";
  feedbackSummary.value = await rulesClient.value.feedbackSummary();
  ruleImprovements.value = await rulesClient.value.ruleImprovements();
}

async function refreshCoverageMatrix() {
  coverageError.value = "";
  coverageRefreshing.value = true;
  try {
    const [latestRules, latestRealSampleSummary, latestFeedbackSummary, latestRuleImprovements] = await Promise.all([
      rulesClient.value.listRules(),
      rulesClient.value.realSamplesSummary(),
      rulesClient.value.feedbackSummary(),
      rulesClient.value.ruleImprovements(),
    ]);
    rules.value = latestRules;
    realSampleSummary.value = latestRealSampleSummary;
    feedbackSummary.value = latestFeedbackSummary;
    ruleImprovements.value = latestRuleImprovements;
    coverageLastChecked.value = new Date().toISOString();
  } catch (err) {
    coverageError.value = err instanceof Error ? err.message : "覆盖矩阵检测失败";
  } finally {
    coverageRefreshing.value = false;
  }
}

function refreshFeedbackFromUi() {
  void runUiTask(
    loadFeedbackSummary,
    (message) => { feedbackError.value = message; },
    "加载人工反馈失败",
  );
}

async function convertFeedbackToRealSample(item: RuleImprovementItem) {
  if (!evaluationCanWrite.value) return;
  feedbackNotice.value = "";
  feedbackError.value = "";
  feedbackBusyId.value = item.rule_id;
  try {
    const sample = await rulesClient.value.convertRuleFeedbackToRealSample(item.rule_id);
    feedbackNotice.value = `已生成真实样本：${sample.name}`;
    await loadRealSamples();
    await loadFeedbackSummary();
  } catch (err) {
    feedbackError.value = err instanceof Error ? err.message : "转换真实样本失败";
  } finally {
    feedbackBusyId.value = null;
  }
}

async function convertFeedbackToCandidate(item: RuleImprovementItem) {
  if (!evaluationCanWrite.value) return;
  feedbackNotice.value = "";
  feedbackError.value = "";
  feedbackBusyId.value = item.rule_id;
  try {
    const candidate = await rulesClient.value.convertRuleFeedbackToCandidate(item.rule_id);
    feedbackNotice.value = `已生成规则候选：${candidate.candidate_id}`;
    await loadRuleCandidates();
    await loadFeedbackSummary();
  } catch (err) {
    feedbackError.value = err instanceof Error ? err.message : "转换规则候选失败";
  } finally {
    feedbackBusyId.value = null;
  }
}

// Lazy loading: each section fetches its own data on first visit only.
type RulesSection = (typeof props)["activeSection"];

const loadedSections = new Set<RulesSection>();
const loadingSections = new Map<RulesSection, Promise<void>>();

const sectionLoaders: Record<RulesSection, () => Promise<boolean>> = {
  library: async () => {
    const results = await Promise.all([
      runUiTask(
        fetchContractTypes,
        (message) => { ruleEditError.value = message; },
        "加载合同类型失败",
      ),
      runUiTask(
        loadRules,
        (message) => { ruleEditError.value = message; },
        "加载规则失败",
      ),
    ]);
    return results.every(Boolean);
  },
  test: async () => {
    const results = await Promise.all([
      runUiTask(
        fetchContractTypes,
        (message) => { ruleEditError.value = message; },
        "加载合同类型失败",
      ),
      runUiTask(
        loadRuleList,
        (message) => { ruleEditError.value = message; },
        "加载规则失败",
      ),
    ]);
    return results.every(Boolean);
  },
  candidates: () => runUiTask(
    loadRuleCandidates,
    (message) => { candidateError.value = message; },
    "加载规则候选失败",
  ),
  // loadEvaluation also pulls real samples and feedback used by the dashboard.
  evaluation: async () => {
    await loadEvaluation(false);
    return !evaluationError.value;
  },
  "real-samples": async () => {
    const results = await Promise.all([
      runUiTask(
        loadRealSamples,
        (message) => { realSampleError.value = message; },
        "加载真实样本失败",
      ),
      // The expected/must-not rule pickers need the rule list.
      runUiTask(
        loadRuleList,
        (message) => { realSampleError.value = message; },
        "加载规则失败",
      ),
    ]);
    return results.every(Boolean);
  },
  feedback: () => runUiTask(
    loadFeedbackSummary,
    (message) => { feedbackError.value = message; },
    "加载人工反馈失败",
  ),
  coverage: async () => {
    await refreshCoverageMatrix();
    return !coverageError.value;
  },
};

function ensureSectionLoaded(section: RulesSection): Promise<void> {
  if (loadedSections.has(section)) return Promise.resolve();
  const inFlight = loadingSections.get(section);
  if (inFlight) return inFlight;
  const loading = sectionLoaders[section]()
    .then((succeeded) => {
      if (succeeded) loadedSections.add(section);
    })
    .finally(() => loadingSections.delete(section));
  loadingSections.set(section, loading);
  return loading;
}

watch(
  () => props.activeSection,
  (section) => {
    if (section !== "library" && breakGlassArmed.value) {
      resetBreakGlass();
    }
    void ensureSectionLoaded(section);
  },
  { immediate: true },
);

watch(
  () => props.feedbackRefreshToken,
  () => {
    if (props.activeSection === "feedback") {
      void runUiTask(
        loadFeedbackSummary,
        (message) => { feedbackError.value = message; },
        "加载人工反馈失败",
      );
    }
  },
);

const coverageRows = computed(() =>
  coverageTopics.map((topic) => {
    const topicRules = rules.value.filter((rule) => coverageRuleMatches(rule, topic.match));
    const enabledRules = topicRules.filter((rule) => rule.enabled);
    const missed = countCaseMatches(coverageCaseIds(realSampleSummary.value, "missed"), topic.match);
    const violations = countCaseMatches(coverageCaseIds(realSampleSummary.value, "violations"), topic.match);
    const feedbackStats = coverageFeedbackStats(ruleImprovements.value, topic.match);
    const source = coverageSourceText(enabledRules);
    const levelState = coverageLevel(enabledRules.length, missed, violations, feedbackStats);
    const priorityState = coveragePriority(missed, violations, feedbackStats);
    return {
      topic: topic.topic,
      source,
      level: levelState.label,
      levelClass: levelState.className,
      priority: priorityState.label,
      priorityClass: priorityState.className,
      next: coverageNextText(topic.next, enabledRules.length, missed, violations, feedbackStats),
    };
  }),
);
</script>

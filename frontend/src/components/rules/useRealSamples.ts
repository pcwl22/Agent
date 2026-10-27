/*
 * Real-sample verification state: registration form, rule pickers, pagination
 * and label verification. Extracted from RulesModelPage.vue with the same
 * behaviour and the same provenance rules.
 */
import { computed, reactive, ref, watch, type ComputedRef } from "vue";

import type { ApiClient } from "../../api";
import { runMutationAndRefresh, runUiTask } from "../../asyncTask";
import {
  beginPageRequest,
  createPageRequestState,
  finishPageRequest,
  isLatestPageRequest,
  mergeUniqueById,
} from "../../cursorPagination";
import { canVerifyRealSampleLabel, realSampleProvenancePresentation } from "../../datasetPresentation";
import { filterRealSampleRules } from "../../realSampleRulePicker";
import type {
  AuthMeResponse,
  EvaluationCaseResult,
  EvaluationSummary,
  RealSample,
  ReviewPerspective,
} from "../../types";
import type { useRuleCatalog } from "./useRuleCatalog";

const LIST_PAGE_SIZE = 50;

export function useRealSamples(
  client: ComputedRef<ApiClient>,
  catalog: ReturnType<typeof useRuleCatalog>,
  identity: ComputedRef<AuthMeResponse | null>,
  canWrite: ComputedRef<boolean>,
) {
  const summary = ref<EvaluationSummary | null>(null);
  const realSamples = ref<RealSample[]>([]);
  const realSamplesHasMore = ref(false);
  const realSamplesCursor = ref<string | null>(null);
  const realSamplesRequest = reactive(createPageRequestState());
  const realSampleName = ref("");
  const realSampleText = ref("");
  const realSamplePerspective = ref<ReviewPerspective>("neutral");
  const samplePerspectiveOptions: Array<{ label: string; value: ReviewPerspective }> = [
    { label: "中立", value: "neutral" },
    { label: "甲方", value: "party_a" },
    { label: "乙方", value: "party_b" },
  ];
  const expectedRuleIds = ref<string[]>([]);
  const mustNotHitIds = ref<string[]>([]);
  const ruleQuery = ref("");
  const expectedPanelOpen = ref(false);
  const mustNotPanelOpen = ref(false);
  const editingRealSampleId = ref<string | null>(null);
  const pendingDeleteRealSampleId = ref<string | null>(null);
  const verifyBusyId = ref<string | null>(null);
  const error = ref("");

  function perspectiveLabel(value: ReviewPerspective): string {
    return samplePerspectiveOptions.find((option) => option.value === value)?.label ?? "中立";
  }

  const filteredExpectedRules = computed(() => filterRealSampleRules(catalog.rules.value, ruleQuery.value));

  const resultMap = computed(() => {
    const pairs = summary.value?.results.map((result) => [result.file, result] as const) ?? [];
    return new Map<string, EvaluationCaseResult>(pairs);
  });

  const realSampleCards = computed(() =>
    realSamples.value.map((sample) => ({
      sample,
      provenance: realSampleProvenancePresentation(sample),
      result: resultMap.value.get(sample.sample_id)
        ?? resultMap.value.get(sample.name)
        ?? null,
    })),
  );

  async function loadRealSamples(append = false) {
    const generation = beginPageRequest(realSamplesRequest, append);
    if (generation === null) return;
    error.value = "";
    try {
      const pageRequest = client.value.listRealSamples(
        LIST_PAGE_SIZE, append ? realSamplesCursor.value : null,
      );
      const [page, summaryResult] = append
        ? [await pageRequest, null]
        : await Promise.all([pageRequest, client.value.realSamplesSummary()]);
      if (!isLatestPageRequest(realSamplesRequest, generation)) return;
      realSamples.value = append
        ? mergeUniqueById(realSamples.value, page.items, (item) => item.sample_id)
        : page.items;
      realSamplesCursor.value = page.next_cursor ?? null;
      realSamplesHasMore.value = page.has_more;
      if (summaryResult) summary.value = summaryResult;
    } finally {
      finishPageRequest(realSamplesRequest, generation, append);
    }
  }

  async function saveRealSample() {
    if (!canWrite.value) return;
    error.value = "";
    const payload = {
      name: realSampleName.value,
      text: realSampleText.value,
      expected_rule_ids: expectedRuleIds.value,
      must_not_hit: mustNotHitIds.value,
      source_label: "real_contract",
      review_perspective: realSamplePerspective.value,
    };
    await runMutationAndRefresh(
      async () => {
        if (editingRealSampleId.value) {
          await client.value.updateRealSample(editingRealSampleId.value, payload);
        } else {
          await client.value.createRealSample(payload);
        }
      },
      resetForm,
      loadRealSamples,
      (message) => {
        error.value = message;
      },
      "保存真实样本失败",
    );
  }

  function resetForm() {
    editingRealSampleId.value = null;
    realSampleName.value = "";
    realSampleText.value = "";
    expectedRuleIds.value = [];
    mustNotHitIds.value = [];
    realSamplePerspective.value = "neutral";
    resetRulePicker();
  }

  function editRealSample(sample: RealSample) {
    if (!canWrite.value) return;
    resetRulePicker();
    editingRealSampleId.value = sample.sample_id;
    realSampleName.value = sample.name;
    realSampleText.value = sample.redacted_text;
    expectedRuleIds.value = [...sample.expected_rule_ids];
    mustNotHitIds.value = [...sample.must_not_hit];
    realSamplePerspective.value = sample.review_perspective;
  }

  async function deleteRealSample(sampleId: string) {
    if (!canWrite.value) return;
    error.value = "";
    await runMutationAndRefresh(
      () => client.value.deleteRealSample(sampleId),
      () => {
        pendingDeleteRealSampleId.value = null;
        if (editingRealSampleId.value === sampleId) {
          resetForm();
        }
      },
      loadRealSamples,
      (message) => {
        error.value = message;
      },
      "删除真实样本失败",
    );
  }

  function resetRulePicker() {
    ruleQuery.value = "";
    expectedPanelOpen.value = false;
    mustNotPanelOpen.value = false;
  }

  function updateExpectedRulePanel(open: boolean) {
    expectedPanelOpen.value = open;
  }

  function updateMustNotRulePanel(open: boolean) {
    mustNotPanelOpen.value = open;
  }

  function canVerifyRealSample(sample: RealSample): boolean {
    return canVerifyRealSampleLabel(
      sample,
      identity.value?.actor_id,
      identity.value?.capabilities.evaluation_verify ?? false,
    );
  }

  function requiresIndependentVerifier(sample: RealSample): boolean {
    return Boolean(
      identity.value?.capabilities.evaluation_verify
      && sample.label_provenance.status === "provisional"
      && sample.label_provenance.labeled_by === identity.value.actor_id,
    );
  }

  async function verifyRealSample(sample: RealSample, split: "validation" | "holdout") {
    error.value = "";
    verifyBusyId.value = sample.sample_id;
    try {
      await client.value.verifyRealSample(
        sample.sample_id,
        split,
        sample.label_provenance.label_fingerprint,
        sample.review_perspective,
      );
      await loadRealSamples();
    } catch (err) {
      error.value = err instanceof Error ? err.message : "验证真实样本失败";
    } finally {
      verifyBusyId.value = null;
    }
  }

  function toggleExpectedRule(ruleId: string, checked: boolean) {
    if (checked && !expectedRuleIds.value.includes(ruleId)) {
      expectedRuleIds.value = [...expectedRuleIds.value, ruleId];
      mustNotHitIds.value = mustNotHitIds.value.filter((id) => id !== ruleId);
    } else if (!checked) {
      expectedRuleIds.value = expectedRuleIds.value.filter((id) => id !== ruleId);
    }
  }

  function toggleMustNotRule(ruleId: string, checked: boolean) {
    if (checked && !mustNotHitIds.value.includes(ruleId)) {
      mustNotHitIds.value = [...mustNotHitIds.value, ruleId];
      expectedRuleIds.value = expectedRuleIds.value.filter((id) => id !== ruleId);
    } else if (!checked) {
      mustNotHitIds.value = mustNotHitIds.value.filter((id) => id !== ruleId);
    }
  }

  function refreshRealSamplesFromUi() {
    void runUiTask(
      loadRealSamples,
      (message) => { error.value = message; },
      "加载真实样本失败",
    );
  }

  function loadMoreRealSamplesFromUi() {
    void runUiTask(
      () => loadRealSamples(true),
      (message) => { error.value = message; },
      "加载更多真实样本失败",
    );
  }

  watch(ruleQuery, (query) => {
    if (!query.trim()) return;
    expectedPanelOpen.value = true;
    mustNotPanelOpen.value = true;
  });

  return {
    summary,
    realSamples,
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
    error,
    perspectiveLabel,
    loadRealSamples,
    saveRealSample,
    resetForm,
    editRealSample,
    deleteRealSample,
    resetRulePicker,
    updateExpectedRulePanel,
    updateMustNotRulePanel,
    canVerifyRealSample,
    requiresIndependentVerifier,
    verifyRealSample,
    toggleExpectedRule,
    toggleMustNotRule,
    refreshRealSamplesFromUi,
    loadMoreRealSamplesFromUi,
  };
}

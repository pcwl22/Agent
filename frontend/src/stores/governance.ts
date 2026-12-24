import { computed, reactive, ref } from "vue";
import { defineStore } from "pinia";
import type {
  ContractTypeOption,
  EvaluationCaseResult,
  EvaluationSummary,
  FeedbackSummary,
  RealSample,
  ReviewPerspective,
  RuleCandidateItem,
  RuleImprovementItem,
  RuleItem,
  RuleVersion,
  RuleVersionDiff,
} from "@/types";
import { runMutationAndRefresh, runUiTask } from "@/utils/asyncTask";
import { createOrReuseCandidateIteration } from "@/utils/candidateIteration";
import {
  coverageCaseIds,
  coverageFeedbackStats,
  coverageLevel,
  coverageNextText,
  coveragePriority,
  coverageRuleMatches,
  coverageSourceText,
  coverageTopics,
  countCaseMatches,
} from "@/utils/coverageMatrix";
import {
  beginPageRequest,
  createPageRequestState,
  finishPageRequest,
  isLatestPageRequest,
  mergeUniqueById,
} from "@/utils/cursorPagination";
import { canVerifyRealSampleLabel, realSampleProvenancePresentation } from "@/utils/datasetPresentation";
import { filterRealSampleRules } from "@/utils/realSampleRulePicker";
import { resolveRuleAccess } from "@/utils/ruleAccess";
import { ruleBelongsToContractType, ruleScope } from "@/utils/ruleDisplay";
import { useAuthStore } from "./auth";

const LIST_PAGE_SIZE = 50;

export const useGovernanceStore = defineStore("governance", () => {
  const auth = useAuthStore();

  // Catalog
  const rules = ref<RuleItem[]>([]);
  const contractTypes = ref<ContractTypeOption[]>([{ value: "all", label: "全部合同" }]);
  const rulesLoading = ref(false);

  // Rule Library
  const selectedRuleId = ref<string | null>(null);
  const scopeFilter = ref<"all" | "general" | "dedicated">("all");
  const contractTypeFilter = ref("all");
  const ruleKeywordFilter = ref("");
  const breakGlassArmed = ref(false);
  const ruleEditError = ref("");
  const ruleVersions = ref<RuleVersion[]>([]);
  const ruleVersionsHasMore = ref(false);
  const ruleVersionsCursor = ref<string | null>(null);
  const ruleVersionsRequest = reactive(createPageRequestState());
  const latestVersionDiff = ref<RuleVersionDiff | null>(null);
  const ruleVersionNotice = ref("");
  const ruleVersionError = ref("");

  // Rule Candidates
  const candidates = ref<RuleCandidateItem[]>([]);
  const candidatesHasMore = ref(false);
  const candidatesCursor = ref<string | null>(null);
  const candidatesRequest = reactive(createPageRequestState());
  const locallyRejectedIds = new Set<string>();
  const candidateNotice = ref("");
  const candidateError = ref("");
  const candidateBusyId = ref<string | null>(null);

  // Real Samples
  const realSampleSummary = ref<EvaluationSummary | null>(null);
  const realSamples = ref<RealSample[]>([]);
  const realSamplesHasMore = ref(false);
  const realSamplesCursor = ref<string | null>(null);
  const realSamplesRequest = reactive(createPageRequestState());
  const realSampleError = ref("");
  const verifyBusyId = ref<string | null>(null);

  // Feedback
  const feedbackSummary = ref<FeedbackSummary | null>(null);
  const improvements = ref<RuleImprovementItem[]>([]);
  const feedbackNotice = ref("");
  const feedbackError = ref("");
  const feedbackBusyId = ref<string | null>(null);

  // Evaluation
  const evaluation = ref<EvaluationSummary | null>(null);
  const evaluationRefreshing = ref(false);
  const evaluationNotice = ref("");
  const evaluationError = ref("");

  // Coverage
  const coverageRefreshing = ref(false);
  const coverageError = ref("");
  const coverageLastChecked = ref("");

  const ruleAccess = computed(() => resolveRuleAccess(auth.identity, breakGlassArmed.value));
  const evaluationCanWrite = computed(() => auth.capabilities?.evaluation_write === true);

  const ruleGovernanceTitle = computed(() => {
    if (ruleAccess.value.localDevelopment) return "本地开发模式：允许直接编辑运行时规则";
    if (ruleAccess.value.breakGlassArmed) return "紧急直改已启用";
    if (ruleAccess.value.breakGlassAvailable) return "生产规则默认只读";
    if (!auth.identity) return "身份能力尚未确认，规则保持只读";
    return "当前身份只能查看生产规则";
  });

  const ruleGovernanceDescription = computed(() => {
    if (ruleAccess.value.localDevelopment) return "本地未启用认证，修改会直接作用于当前开发运行时。";
    if (ruleAccess.value.breakGlassArmed) return "当前操作会绕过候选评估与审批，仅用于生产事故紧急处置。";
    if (ruleAccess.value.breakGlassAvailable) return "如需事故处置，可显式启用 break-glass；常规变更应走候选迭代。";
    return "常规变更请通过人工反馈、规则候选、隔离评估和审批晋级完成。";
  });

  function ruleMatchesBaseFilters(rule: RuleItem): boolean {
    if (scopeFilter.value !== "all" && ruleScope(rule) !== scopeFilter.value) return false;
    const kw = ruleKeywordFilter.value.trim().toLocaleLowerCase();
    if (kw) {
      const text = [rule.name, rule.display_id, rule.id, rule.reference, rule.suggestion]
        .join("\n")
        .toLocaleLowerCase();
      if (!text.includes(kw)) return false;
    }
    return true;
  }

  const filteredRules = computed(() =>
    rules.value.filter(
      (rule) => ruleMatchesBaseFilters(rule) && ruleBelongsToContractType(rule, contractTypeFilter.value),
    ),
  );

  const selectedRule = computed(
    () => filteredRules.value.find((rule) => rule.id === selectedRuleId.value) ?? filteredRules.value[0] ?? null,
  );

  const contractTypeClassifications = computed(() =>
    contractTypes.value.map((option) => ({
      ...option,
      count: rules.value.filter(
        (rule) => ruleMatchesBaseFilters(rule) && ruleBelongsToContractType(rule, option.value),
      ).length,
    })),
  );

  const sampleResultMap = computed(() => {
    const pairs = realSampleSummary.value?.results.map((result) => [result.file, result] as const) ?? [];
    return new Map<string, EvaluationCaseResult>(pairs);
  });

  const realSampleCards = computed(() =>
    realSamples.value.map((sample) => ({
      sample,
      provenance: realSampleProvenancePresentation(sample),
      result:
        sampleResultMap.value.get(sample.sample_id) ??
        sampleResultMap.value.get(sample.name) ??
        null,
    })),
  );

  const coverageRows = computed(() => {
    const missedIds = coverageCaseIds(realSampleSummary.value, "missed");
    const violationIds = coverageCaseIds(realSampleSummary.value, "violations");
    return coverageTopics.map((topic) => {
      const matchedRules = rules.value.filter((rule) => coverageRuleMatches(rule, topic.match));
      const missed = countCaseMatches(missedIds, topic.match);
      const violations = countCaseMatches(violationIds, topic.match);
      const feedbackStats = coverageFeedbackStats(improvements.value, topic.match);
      const level = coverageLevel(matchedRules.length, missed, violations, feedbackStats);
      const priority = coveragePriority(missed, violations, feedbackStats);
      return {
        topic: topic.topic,
        source: coverageSourceText(matchedRules),
        ruleCount: matchedRules.length,
        missed,
        violations,
        level: level.label,
        levelTheme: level.theme,
        priority: priority.label,
        priorityTheme: priority.theme,
        next: coverageNextText(topic.next, matchedRules.length, missed, violations, feedbackStats),
      };
    });
  });

  async function fetchCatalog(): Promise<void> {
    if (!auth.isAuthenticated) return;
    rulesLoading.value = true;
    try {
      const [fetchedRules, fetchedTypes] = await Promise.all([
        auth.client.listRules(),
        auth.client.listContractTypes().catch(() => [{ value: "all", label: "全部合同" }]),
      ]);
      if (!auth.isAuthenticated) return;
      rules.value = fetchedRules;
      contractTypes.value = fetchedTypes.length ? fetchedTypes : [{ value: "all", label: "全部合同" }];
      if (!selectedRuleId.value && filteredRules.value.length) {
        selectedRuleId.value = filteredRules.value[0].id;
      }
    } catch (err) {
      if (auth.isAuthenticated) {
        ruleEditError.value = err instanceof Error ? err.message : "加载规则目录失败";
      }
    } finally {
      rulesLoading.value = false;
    }
  }

  async function loadRuleVersions(append = false): Promise<void> {
    if (!auth.isAuthenticated) return;
    const generation = beginPageRequest(ruleVersionsRequest, append);
    if (generation === null) return;
    ruleVersionError.value = "";
    try {
      const pageRequest = auth.client.listRuleVersions(
        LIST_PAGE_SIZE,
        append ? ruleVersionsCursor.value : null,
      );
      const [page, diffResult] = append
        ? [await pageRequest, null]
        : await Promise.all([pageRequest, auth.client.latestRuleVersionDiff().catch(() => null)]);
      if (!isLatestPageRequest(ruleVersionsRequest, generation)) return;
      ruleVersions.value = append
        ? mergeUniqueById(ruleVersions.value, page.items, (item) => item.version_id)
        : page.items;
      ruleVersionsCursor.value = page.next_cursor ?? null;
      ruleVersionsHasMore.value = page.has_more;
      if (diffResult) latestVersionDiff.value = diffResult;
    } catch (err) {
      ruleVersionError.value = err instanceof Error ? err.message : "加载规则版本失败";
    } finally {
      finishPageRequest(ruleVersionsRequest, generation, append);
    }
  }

  async function updateRule(ruleId: string, patch: Partial<RuleItem>): Promise<boolean> {
    if (!ruleAccess.value.canDirectEdit) return false;
    ruleEditError.value = "";
    try {
      const updated = await auth.client.updateRule(ruleId, patch);
      rules.value = rules.value.map((rule) => (rule.id === updated.id ? updated : rule));
      return true;
    } catch (err) {
      ruleEditError.value = err instanceof Error ? err.message : "更新规则失败";
      return false;
    }
  }

  async function deleteRule(ruleId: string): Promise<boolean> {
    if (!ruleAccess.value.canDirectEdit) return false;
    ruleEditError.value = "";
    try {
      await auth.client.deleteRule(ruleId);
      rules.value = rules.value.filter((rule) => rule.id !== ruleId);
      selectedRuleId.value = filteredRules.value[0]?.id ?? rules.value[0]?.id ?? null;
      return true;
    } catch (err) {
      ruleEditError.value = err instanceof Error ? err.message : "删除规则失败";
      return false;
    }
  }

  async function saveRuleVersion(message = "工作台保存规则版本"): Promise<boolean> {
    if (!ruleAccess.value.canSaveVersion) return false;
    ruleVersionError.value = "";
    ruleVersionNotice.value = "";
    try {
      const version = await auth.client.saveRuleVersion(message);
      ruleVersionNotice.value = `已保存版本 ${version.version_id}（${version.rule_count} 条规则）`;
      await loadRuleVersions();
      return true;
    } catch (err) {
      ruleVersionError.value = err instanceof Error ? err.message : "保存规则版本失败";
      return false;
    }
  }

  async function rollbackRuleVersion(versionId: string): Promise<boolean> {
    if (!ruleAccess.value.canDirectEdit) return false;
    ruleVersionError.value = "";
    ruleVersionNotice.value = "";
    try {
      await auth.client.rollbackRuleVersion(versionId);
      await fetchCatalog();
      await loadRuleVersions();
      ruleVersionNotice.value = `已紧急回滚运行时规则至 ${versionId}`;
      return true;
    } catch (err) {
      ruleVersionError.value = err instanceof Error ? err.message : "回滚规则版本失败";
      return false;
    }
  }

  async function deleteRuleVersion(versionId: string): Promise<boolean> {
    if (!ruleAccess.value.canDirectEdit) return false;
    ruleVersionError.value = "";
    ruleVersionNotice.value = "";
    try {
      await auth.client.deleteRuleVersion(versionId);
      await loadRuleVersions();
      ruleVersionNotice.value = `已删除历史版本 ${versionId}`;
      return true;
    } catch (err) {
      ruleVersionError.value = err instanceof Error ? err.message : "删除规则版本失败";
      return false;
    }
  }

  async function loadRuleCandidates(append = false): Promise<void> {
    const generation = beginPageRequest(candidatesRequest, append);
    if (generation === null) return;
    candidateError.value = "";
    try {
      const page = await auth.client.listRuleCandidates(
        "open",
        LIST_PAGE_SIZE,
        append ? candidatesCursor.value : null,
      );
      if (!isLatestPageRequest(candidatesRequest, generation)) return;
      const visible = page.items.filter(
        (c) => c.status === "open" && !locallyRejectedIds.has(c.candidate_id),
      );
      candidates.value = append
        ? mergeUniqueById(candidates.value, visible, (item) => item.candidate_id)
        : visible;
      candidatesCursor.value = page.next_cursor ?? null;
      candidatesHasMore.value = page.has_more;
    } catch (err) {
      candidateError.value = err instanceof Error ? err.message : "加载规则候选失败";
    } finally {
      finishPageRequest(candidatesRequest, generation, append);
    }
  }

  async function createIterationForCandidate(candidateId: string): Promise<string | null> {
    if (!ruleAccess.value.canEvaluateCandidate) return null;
    candidateNotice.value = "";
    candidateError.value = "";
    candidateBusyId.value = candidateId;
    try {
      const result = await createOrReuseCandidateIteration(auth.client, candidateId);
      candidateNotice.value = result.reused
        ? `已复用候选 ${candidateId} 的迭代记录。`
        : `候选 ${candidateId} 已完成隔离评估。`;
      return result.run.iteration_id;
    } catch (err) {
      candidateError.value = err instanceof Error ? err.message : "创建候选迭代失败";
      return null;
    } finally {
      candidateBusyId.value = null;
    }
  }

  async function rejectCandidate(candidateId: string): Promise<boolean> {
    if (!evaluationCanWrite.value) return false;
    candidateNotice.value = "";
    candidateError.value = "";
    candidateBusyId.value = candidateId;
    try {
      const result = await auth.client.rejectRuleCandidate(candidateId);
      if (result.candidate.status !== "rejected") {
        throw new Error("后端未确认候选已驳回，请刷新后重试");
      }
      locallyRejectedIds.add(candidateId);
      candidates.value = candidates.value.filter((item) => item.candidate_id !== candidateId);
      candidateNotice.value = result.message;
      await loadRuleCandidates();
      return true;
    } catch (err) {
      candidateError.value = err instanceof Error ? err.message : "驳回规则候选失败";
      return false;
    } finally {
      candidateBusyId.value = null;
    }
  }

  async function loadRealSamples(append = false): Promise<void> {
    const generation = beginPageRequest(realSamplesRequest, append);
    if (generation === null) return;
    realSampleError.value = "";
    try {
      const pageRequest = auth.client.listRealSamples(
        LIST_PAGE_SIZE,
        append ? realSamplesCursor.value : null,
      );
      const [page, summaryResult] = append
        ? [await pageRequest, null]
        : await Promise.all([pageRequest, auth.client.realSamplesSummary()]);
      if (!isLatestPageRequest(realSamplesRequest, generation)) return;
      realSamples.value = append
        ? mergeUniqueById(realSamples.value, page.items, (item) => item.sample_id)
        : page.items;
      realSamplesCursor.value = page.next_cursor ?? null;
      realSamplesHasMore.value = page.has_more;
      if (summaryResult) realSampleSummary.value = summaryResult;
    } catch (err) {
      realSampleError.value = err instanceof Error ? err.message : "加载真实样本失败";
    } finally {
      finishPageRequest(realSamplesRequest, generation, append);
    }
  }

  async function saveRealSample(
    editingId: string | null,
    payload: {
      name: string;
      text: string;
      expected_rule_ids: string[];
      must_not_hit: string[];
      review_perspective: ReviewPerspective;
    },
  ): Promise<boolean> {
    if (!evaluationCanWrite.value) return false;
    realSampleError.value = "";
    const reqPayload = { ...payload, source_label: "real_contract" };
    return runMutationAndRefresh(
      async () => {
        if (editingId) {
          await auth.client.updateRealSample(editingId, reqPayload);
        } else {
          await auth.client.createRealSample(reqPayload);
        }
      },
      () => {},
      () => loadRealSamples(),
      (msg) => {
        realSampleError.value = msg;
      },
      "保存真实样本失败",
    );
  }

  async function deleteRealSample(sampleId: string): Promise<boolean> {
    if (!evaluationCanWrite.value) return false;
    realSampleError.value = "";
    return runMutationAndRefresh(
      () => auth.client.deleteRealSample(sampleId),
      () => {},
      () => loadRealSamples(),
      (msg) => {
        realSampleError.value = msg;
      },
      "删除真实样本失败",
    );
  }

  function canVerifySample(sample: RealSample): boolean {
    return canVerifyRealSampleLabel(
      sample,
      auth.identity?.actor_id,
      auth.capabilities?.evaluation_verify ?? false,
    );
  }

  function requiresIndependentVerifier(sample: RealSample): boolean {
    return Boolean(
      auth.capabilities?.evaluation_verify &&
        sample.label_provenance.status === "provisional" &&
        sample.label_provenance.labeled_by === auth.identity?.actor_id,
    );
  }

  async function verifyRealSample(sample: RealSample, split: "validation" | "holdout"): Promise<boolean> {
    if (!canVerifySample(sample)) return false;
    verifyBusyId.value = sample.sample_id;
    realSampleError.value = "";
    try {
      await auth.client.verifyRealSample(
        sample.sample_id,
        split,
        sample.label_provenance.label_fingerprint,
        sample.review_perspective,
      );
      await loadRealSamples();
      return true;
    } catch (err) {
      realSampleError.value = err instanceof Error ? err.message : "验证样本失败";
      return false;
    } finally {
      verifyBusyId.value = null;
    }
  }

  async function loadFeedback(): Promise<void> {
    feedbackError.value = "";
    try {
      const [summary, items] = await Promise.all([
        auth.client.feedbackSummary(),
        auth.client.ruleImprovements(),
      ]);
      feedbackSummary.value = summary;
      improvements.value = items;
    } catch (err) {
      feedbackError.value = err instanceof Error ? err.message : "加载人工反馈失败";
    }
  }

  async function convertFeedbackToSample(ruleId: string): Promise<boolean> {
    if (!evaluationCanWrite.value) return false;
    feedbackBusyId.value = ruleId;
    feedbackError.value = "";
    feedbackNotice.value = "";
    try {
      const created = await auth.client.convertRuleFeedbackToRealSample(ruleId);
      feedbackNotice.value = `已将反馈沉淀为真实样本：${created.name}`;
      await Promise.all([loadFeedback(), loadRealSamples()]);
      return true;
    } catch (err) {
      feedbackError.value = err instanceof Error ? err.message : "沉淀真实样本失败";
      return false;
    } finally {
      feedbackBusyId.value = null;
    }
  }

  async function convertFeedbackToCandidate(ruleId: string): Promise<boolean> {
    if (!evaluationCanWrite.value) return false;
    feedbackBusyId.value = ruleId;
    feedbackError.value = "";
    feedbackNotice.value = "";
    try {
      const created = await auth.client.convertRuleFeedbackToCandidate(ruleId);
      feedbackNotice.value = `已生成规则候选：${created.title}`;
      await Promise.all([loadFeedback(), loadRuleCandidates()]);
      return true;
    } catch (err) {
      feedbackError.value = err instanceof Error ? err.message : "生成规则候选失败";
      return false;
    } finally {
      feedbackBusyId.value = null;
    }
  }

  async function loadEvaluation(record = true): Promise<void> {
    evaluationRefreshing.value = true;
    evaluationError.value = "";
    if (record) evaluationNotice.value = "";
    try {
      evaluation.value = record
        ? await auth.client.createEvaluationRun()
        : await auth.client.evaluationSummary();
      await Promise.all([
        auth.capabilities?.evaluation_read ? loadRealSamples().catch(() => {}) : Promise.resolve(),
        auth.capabilities?.evaluation_read ? loadFeedback().catch(() => {}) : Promise.resolve(),
      ]);
      if (record) evaluationNotice.value = "已记录本次评估结果。";
    } catch (err) {
      evaluationError.value = err instanceof Error ? err.message : "加载评估仪表盘失败";
    } finally {
      evaluationRefreshing.value = false;
    }
  }

  async function resetEvaluation(): Promise<void> {
    if (!evaluationCanWrite.value) return;
    evaluationRefreshing.value = true;
    evaluationNotice.value = "";
    evaluationError.value = "";
    try {
      await auth.client.resetEvaluationRuns();
      evaluation.value = await auth.client.evaluationSummary();
      evaluationNotice.value = "评估趋势已重置，真实样本、规则和反馈未受影响。";
    } catch (err) {
      evaluationError.value = err instanceof Error ? err.message : "重置评估趋势失败";
    } finally {
      evaluationRefreshing.value = false;
    }
  }

  async function refreshCoverage(): Promise<void> {
    coverageRefreshing.value = true;
    coverageError.value = "";
    try {
      await Promise.all([
        fetchCatalog(),
        auth.capabilities?.evaluation_read ? loadRealSamples() : Promise.resolve(),
        auth.capabilities?.evaluation_read ? loadFeedback() : Promise.resolve(),
      ]);
      coverageLastChecked.value = new Date().toISOString();
    } catch (err) {
      coverageError.value = err instanceof Error ? err.message : "检测覆盖矩阵失败";
    } finally {
      coverageRefreshing.value = false;
    }
  }

  function searchPickerRules(query: string): RuleItem[] {
    return filterRealSampleRules(rules.value, query);
  }

  function reset(): void {
    rules.value = [];
    selectedRuleId.value = null;
    breakGlassArmed.value = false;
    ruleVersions.value = [];
    latestVersionDiff.value = null;
    candidates.value = [];
    locallyRejectedIds.clear();
    realSamples.value = [];
    realSampleSummary.value = null;
    feedbackSummary.value = null;
    improvements.value = [];
    evaluation.value = null;
    coverageLastChecked.value = "";
  }

  return {
    rules,
    contractTypes,
    rulesLoading,
    selectedRuleId,
    scopeFilter,
    contractTypeFilter,
    ruleKeywordFilter,
    breakGlassArmed,
    ruleEditError,
    ruleVersions,
    ruleVersionsHasMore,
    ruleVersionsRequest,
    latestVersionDiff,
    ruleVersionNotice,
    ruleVersionError,
    candidates,
    candidatesHasMore,
    candidatesRequest,
    candidateNotice,
    candidateError,
    candidateBusyId,
    realSampleSummary,
    realSamples,
    realSamplesHasMore,
    realSamplesRequest,
    realSampleError,
    verifyBusyId,
    feedbackSummary,
    improvements,
    feedbackNotice,
    feedbackError,
    feedbackBusyId,
    evaluation,
    evaluationRefreshing,
    evaluationNotice,
    evaluationError,
    coverageRefreshing,
    coverageError,
    coverageLastChecked,
    ruleAccess,
    evaluationCanWrite,
    ruleGovernanceTitle,
    ruleGovernanceDescription,
    filteredRules,
    selectedRule,
    contractTypeClassifications,
    realSampleCards,
    coverageRows,
    fetchCatalog,
    loadRuleVersions,
    updateRule,
    deleteRule,
    saveRuleVersion,
    rollbackRuleVersion,
    deleteRuleVersion,
    loadRuleCandidates,
    createIterationForCandidate,
    rejectCandidate,
    loadRealSamples,
    saveRealSample,
    deleteRealSample,
    canVerifySample,
    requiresIndependentVerifier,
    verifyRealSample,
    loadFeedback,
    convertFeedbackToSample,
    convertFeedbackToCandidate,
    loadEvaluation,
    resetEvaluation,
    refreshCoverage,
    searchPickerRules,
    reset,
    runUiTask,
  };
});

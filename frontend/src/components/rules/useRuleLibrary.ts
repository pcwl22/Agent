/*
 * Rules library state: filtering, runtime editing, break-glass access and the
 * version history. Extracted from RulesModelPage.vue unchanged apart from the
 * event-shaped parameters, which now receive plain values from the child
 * components.
 */
import { computed, reactive, ref, watch, type ComputedRef } from "vue";

import type { ApiClient } from "../../api";
import { runUiTask } from "../../asyncTask";
import {
  beginPageRequest,
  createPageRequestState,
  finishPageRequest,
  isLatestPageRequest,
  mergeUniqueById,
} from "../../cursorPagination";
import { resolveRuleAccess } from "../../ruleAccess";
import { ruleBelongsToContractType, ruleScope } from "../../ruleDisplay";
import type { AuthMeResponse, RuleItem, RuleVersion, RuleVersionDiff } from "../../types";
import type { useRuleCatalog } from "./useRuleCatalog";

const LIST_PAGE_SIZE = 50;

export function useRuleLibrary(
  client: ComputedRef<ApiClient>,
  catalog: ReturnType<typeof useRuleCatalog>,
  identity: ComputedRef<AuthMeResponse | null>,
) {
  const selectedRuleId = ref<string | null>(null);
  const pendingDeleteRuleId = ref<string | null>(null);
  const ruleScopeFilter = ref<"all" | "general" | "dedicated">("all");
  const ruleContractTypeFilter = ref("all");
  const ruleEditError = ref("");
  const breakGlassArmed = ref(false);
  const ruleVersionNotice = ref("");
  const ruleVersionError = ref("");
  const pendingDeleteRuleVersionId = ref<string | null>(null);
  const ruleVersions = ref<RuleVersion[]>([]);
  const ruleVersionsHasMore = ref(false);
  const ruleVersionsCursor = ref<string | null>(null);
  const ruleVersionsRequest = reactive(createPageRequestState());
  const latestVersionDiff = ref<RuleVersionDiff | null>(null);

  const ruleAccess = computed(() => resolveRuleAccess(identity.value, breakGlassArmed.value));

  const ruleGovernanceTitle = computed(() => {
    if (ruleAccess.value.localDevelopment) return "本地开发模式：允许直接编辑运行时规则";
    if (ruleAccess.value.breakGlassArmed) return "紧急直改已启用";
    if (ruleAccess.value.breakGlassAvailable) return "生产规则默认只读";
    if (!identity.value) return "身份能力尚未确认，规则保持只读";
    return "当前身份只能查看生产规则";
  });

  const ruleGovernanceDescription = computed(() => {
    if (ruleAccess.value.localDevelopment) return "本地未启用认证，修改会直接作用于当前开发运行时。";
    if (ruleAccess.value.breakGlassArmed) return "当前操作会绕过候选评估与审批，仅用于生产事故紧急处置。";
    if (ruleAccess.value.breakGlassAvailable) return "如需事故处置，可显式启用 break-glass；常规变更应走候选迭代。";
    return "常规变更请通过人工反馈、规则候选、隔离评估和审批晋级完成。";
  });

  const scopeOptions: Array<{ label: string; value: "all" | "general" | "dedicated" }> = [
    { label: "全部", value: "all" },
    { label: "通用", value: "general" },
    { label: "专属", value: "dedicated" },
  ];

  function ruleMatchesBaseFilters(rule: RuleItem): boolean {
    return ruleScopeFilter.value === "all" || ruleScope(rule) === ruleScopeFilter.value;
  }

  function ruleAppliesToFilter(rule: RuleItem, contractType: string): boolean {
    return ruleBelongsToContractType(rule, contractType);
  }

  const filteredRules = computed(() =>
    catalog.rules.value.filter((rule) =>
      ruleMatchesBaseFilters(rule)
      && ruleAppliesToFilter(rule, ruleContractTypeFilter.value),
    ),
  );

  const selectedRule = computed(() =>
    filteredRules.value.find((rule) => rule.id === selectedRuleId.value) ?? filteredRules.value[0] ?? null,
  );

  const contractTypeClassifications = computed(() =>
    catalog.contractTypes.value.map((option) => ({
      ...option,
      count: catalog.rules.value.filter(
        (rule) => ruleMatchesBaseFilters(rule) && ruleBelongsToContractType(rule, option.value),
      ).length,
    })),
  );

  async function loadRuleList() {
    await catalog.fetchRules();
    if (!selectedRuleId.value && filteredRules.value.length) {
      selectedRuleId.value = filteredRules.value[0].id;
    }
  }

  async function loadRules() {
    await loadRuleList();
    await loadRuleVersions();
  }

  async function updateSelectedRule(patch: Partial<RuleItem>) {
    if (!selectedRule.value || !ruleAccess.value.canDirectEdit) return;
    ruleEditError.value = "";
    try {
      const updated = await client.value.updateRule(selectedRule.value.id, patch);
      catalog.rules.value = catalog.rules.value.map((rule) => (rule.id === updated.id ? updated : rule));
    } catch (err) {
      ruleEditError.value = err instanceof Error ? err.message : "更新规则失败";
    }
  }

  async function toggleSelectedRule(enabled: boolean) {
    await updateSelectedRule({ enabled });
  }

  async function updateSelectedPatterns(values: string[]) {
    if (!selectedRule.value) return;
    if (selectedRule.value.type === "presence") {
      await updateSelectedRule({ keywords: values });
    } else {
      await updateSelectedRule({ any_of: values });
    }
  }

  async function updateSelectedContractTypes(values: string[]) {
    await updateSelectedRule({ contract_types: values });
  }

  async function deleteSelectedRule() {
    if (!selectedRule.value || !ruleAccess.value.canDirectEdit) return;
    const deletedId = selectedRule.value.id;
    ruleEditError.value = "";
    try {
      await client.value.deleteRule(deletedId);
      catalog.rules.value = catalog.rules.value.filter((rule) => rule.id !== deletedId);
      pendingDeleteRuleId.value = null;
      selectedRuleId.value = filteredRules.value[0]?.id ?? catalog.rules.value[0]?.id ?? null;
    } catch (err) {
      ruleEditError.value = err instanceof Error ? err.message : "删除规则失败";
    }
  }

  async function saveRuleVersion() {
    if (!ruleAccess.value.canSaveVersion) return;
    ruleVersionNotice.value = "";
    ruleVersionError.value = "";
    const message = `前端保存: ${new Date().toLocaleString()}`;
    try {
      const version = await client.value.saveRuleVersion(message);
      ruleVersionNotice.value = `已保存最新规则版本：${version.version_id}`;
      await loadRuleVersions();
    } catch (err) {
      ruleVersionError.value = err instanceof Error ? err.message : "保存规则版本失败";
    }
  }

  async function loadRuleVersions(append = false) {
    const generation = beginPageRequest(ruleVersionsRequest, append);
    if (generation === null) return;
    ruleVersionError.value = "";
    try {
      const pageRequest = client.value.listRuleVersions(
        LIST_PAGE_SIZE, append ? ruleVersionsCursor.value : null,
      );
      const [page, versionDiff] = append
        ? [await pageRequest, null]
        : await Promise.all([pageRequest, client.value.latestRuleVersionDiff()]);
      if (!isLatestPageRequest(ruleVersionsRequest, generation)) return;
      ruleVersions.value = append
        ? mergeUniqueById(ruleVersions.value, page.items, (item) => item.version_id)
        : page.items;
      ruleVersionsCursor.value = page.next_cursor ?? null;
      ruleVersionsHasMore.value = page.has_more;
      if (versionDiff) latestVersionDiff.value = versionDiff;
    } finally {
      finishPageRequest(ruleVersionsRequest, generation, append);
    }
  }

  async function rollbackRuleVersion(versionId: string) {
    if (!ruleAccess.value.canDirectEdit) return;
    ruleVersionNotice.value = "";
    ruleVersionError.value = "";
    try {
      await client.value.rollbackRuleVersion(versionId);
      ruleVersionNotice.value = `已回滚到规则版本：${versionId}`;
      await loadRules();
    } catch (err) {
      ruleVersionError.value = err instanceof Error ? err.message : "回滚规则版本失败";
    }
  }

  async function deleteRuleVersion(versionId: string) {
    if (!ruleAccess.value.canDirectEdit) return;
    ruleVersionNotice.value = "";
    ruleVersionError.value = "";
    try {
      await client.value.deleteRuleVersion(versionId);
      ruleVersionNotice.value = `已删除规则版本：${versionId}`;
      pendingDeleteRuleVersionId.value = null;
      await loadRuleVersions();
    } catch (err) {
      ruleVersionError.value = err instanceof Error ? err.message : "删除规则版本失败";
    }
  }

  function refreshRulesFromUi() {
    void runUiTask(
      loadRules,
      (message) => { ruleEditError.value = message; },
      "加载规则失败",
    );
  }

  function refreshRuleVersionsFromUi() {
    void runUiTask(
      loadRuleVersions,
      (message) => { ruleVersionError.value = message; },
      "加载规则版本失败",
    );
  }

  function loadMoreRuleVersionsFromUi() {
    void runUiTask(
      () => loadRuleVersions(true),
      (message) => { ruleVersionError.value = message; },
      "加载更多规则版本失败",
    );
  }

  function toggleBreakGlass() {
    if (!ruleAccess.value.breakGlassAvailable || ruleAccess.value.localDevelopment) return;
    if (breakGlassArmed.value) {
      resetBreakGlass();
      return;
    }
    const confirmed = window.confirm(
      "确认启用紧急直改？该模式会绕过候选评估与人工审批，仅应用于生产事故处置。",
    );
    if (confirmed) breakGlassArmed.value = true;
  }

  function resetBreakGlass() {
    breakGlassArmed.value = false;
    pendingDeleteRuleId.value = null;
    pendingDeleteRuleVersionId.value = null;
  }

  watch([ruleScopeFilter, ruleContractTypeFilter], () => {
    if (!selectedRule.value && filteredRules.value.length) {
      selectedRuleId.value = filteredRules.value[0].id;
    }
  });

  watch(
    () => identity.value?.credential_id ?? null,
    () => resetBreakGlass(),
  );

  return {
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
  };
}

/*
 * Shared rule catalog: the rule list and contract-type options used by the
 * library, the rule test page and the real-sample pickers.
 */
import { ref, type ComputedRef } from "vue";

import type { ApiClient } from "../../api";
import { ruleDisplayId } from "../../ruleDisplay";
import type { ContractTypeOption, RuleItem } from "../../types";

export function useRuleCatalog(client: ComputedRef<ApiClient>) {
  const rules = ref<RuleItem[]>([]);
  const contractTypes = ref<ContractTypeOption[]>([{ label: "全部合同", value: "all" }]);

  async function fetchRules() {
    rules.value = await client.value.listRules();
  }

  async function fetchContractTypes() {
    contractTypes.value = await client.value.listContractTypes();
  }

  function ruleIdentifierText(ruleId: string | null | undefined): string {
    const rule = rules.value.find((item) => item.id === ruleId);
    if (!rule) return ruleId || "";
    return ruleDisplayId(rule);
  }

  return {
    rules,
    contractTypes,
    fetchRules,
    fetchContractTypes,
    ruleIdentifierText,
  };
}

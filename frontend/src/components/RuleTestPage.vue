<template>
  <section class="subsection-panel">
    <div class="panel-head compact">
      <div>
        <h4>测试文本</h4>
        <p>粘贴合同条款片段，使用当前运行时规则库即时查看命中结果。</p>
      </div>
      <button class="outline-icon-button button-with-icon" type="button" @click="$emit('refreshRules')">
        <RefreshCw :size="15" aria-hidden="true" />
        <span>刷新规则</span>
      </button>
    </div>

    <div class="rule-test-panel">
      <label class="rule-filter-select">
        合同类型
        <select v-model="ruleTestContractType">
          <option value="auto">自动识别</option>
          <option
            v-for="option in contractTypesWithoutAll"
            :key="option.value"
            :value="option.value"
          >
            {{ option.label }}
          </option>
        </select>
      </label>
      <label>
        测试文本
        <textarea v-model="ruleTestText" rows="8" placeholder="粘贴一段合同条款，测试当前规则库会命中哪些发现。"></textarea>
      </label>
      <div class="inline-actions">
        <button class="primary-button button-with-icon" type="button" :disabled="!ruleTestText.trim() || ruleTestBusy" @click="runRuleTest">
          <ScanSearch :size="16" aria-hidden="true" />
          {{ ruleTestBusy ? "测试中..." : "测试规则" }}
        </button>
        <span class="model-note">{{ ruleTestResults.length }} 条命中</span>
      </div>
      <section v-if="ruleTestError" class="notice error" role="alert">{{ ruleTestError }}</section>
      <div class="test-result-list">
        <article v-for="finding in ruleTestResults" :key="finding.id" class="test-result-card">
          <strong>{{ finding.title }}</strong>
          <small>{{ riskLabel[finding.risk_level] }} / {{ ruleIdentifierText(finding.evidence.rule_id) }}</small>
          <p>{{ finding.detail }}</p>
        </article>
        <section v-if="!ruleTestResults.length" class="empty-results">暂无命中结果。</section>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, ref, type ComputedRef } from "vue";
import { RefreshCw, ScanSearch } from "@lucide/vue";
import type { ApiClient } from "../api";
import { riskLabel } from "../labels";
import { ruleDisplayId } from "../ruleDisplay";
import type { ContractTypeOption, Finding, RuleItem } from "../types";

const props = defineProps<{
  contractTypes: ContractTypeOption[];
  rules: RuleItem[];
}>();

defineEmits<{
  refreshRules: [];
}>();

const ruleTestContractType = ref("auto");
const ruleTestText = ref("");
const ruleTestResults = ref<Finding[]>([]);
const ruleTestBusy = ref(false);
const ruleTestError = ref("");
// Shared ApiClient provided by App.vue; requests use the browser session cookie.
const client = inject("apiClient") as ComputedRef<ApiClient>;
const contractTypesWithoutAll = computed(() =>
  props.contractTypes.filter((option) => option.value !== "all"),
);

async function runRuleTest() {
  ruleTestBusy.value = true;
  ruleTestError.value = "";
  ruleTestResults.value = [];
  try {
    ruleTestResults.value = await client.value.testRules(
      ruleTestText.value,
      ruleTestContractType.value,
    );
  } catch (err) {
    ruleTestError.value = err instanceof Error ? err.message : "规则测试失败，请稍后重试";
  } finally {
    ruleTestBusy.value = false;
  }
}

function ruleIdentifierText(ruleId: string | null | undefined): string {
  const rule = props.rules.find((item) => item.id === ruleId);
  if (!rule) return ruleId || "";
  return ruleDisplayId(rule);
}
</script>

<template>
  <section class="subsection-panel">
    <div class="panel-head compact">
      <div>
        <h4>测试文本</h4>
        <p>粘贴合同条款片段，使用当前运行时规则库即时查看命中结果。</p>
      </div>
      <button class="outline-icon-button" type="button" @click="$emit('refreshRules')">刷新规则</button>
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
        <button class="primary-button" type="button" :disabled="!ruleTestText.trim()" @click="runRuleTest">测试规则</button>
        <span class="model-note">{{ ruleTestResults.length }} 条命中</span>
      </div>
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
import type { ApiClient } from "../api";
import { riskLabel } from "../labels";
import { ruleDisplayId } from "../ruleDisplay";
import type { ContractTypeOption, Finding, RuleItem } from "../types";

const props = defineProps<{
  apiBase: string;
  apiKey: string;
  contractTypes: ContractTypeOption[];
  rules: RuleItem[];
}>();

defineEmits<{
  refreshRules: [];
}>();

const ruleTestContractType = ref("auto");
const ruleTestText = ref("");
const ruleTestResults = ref<Finding[]>([]);
// Shared ApiClient provided by App.vue; ComputedRef keeps apiBase/apiKey reactivity.
const client = inject("apiClient") as ComputedRef<ApiClient>;
const contractTypesWithoutAll = computed(() =>
  props.contractTypes.filter((option) => option.value !== "all"),
);

async function runRuleTest() {
  ruleTestResults.value = await client.value.testRules(
    ruleTestText.value,
    ruleTestContractType.value,
  );
}

function ruleIdentifierText(ruleId: string | null | undefined): string {
  const rule = props.rules.find((item) => item.id === ruleId);
  if (!rule) return ruleId || "";
  return ruleDisplayId(rule);
}
</script>

<template>
  <div class="governance-tab-stack">
    <div class="test-controls-grid">
      <t-card title="规则沙盒测试" subtitle="粘贴合同条款片段，使用当前运行时规则库即时检验命中情况。" :bordered="true">
        <template #actions>
          <t-button variant="outline" size="small" @click="gov.fetchCatalog()">
            <template #icon><RefreshIcon /></template>
            刷新规则
          </t-button>
        </template>

        <t-form label-align="top">
          <t-form-item label="合同类型">
            <t-select v-model="contractType" :options="typeOptions" />
          </t-form-item>
          <t-form-item label="待测合同文本">
            <t-textarea
              v-model="testText"
              :autosize="{ minRows: 8, maxRows: 16 }"
              placeholder="粘贴一段合同条款（例如：甲方应在收到发票后120日内付款，违约金按合同总额35%计算...）"
            />
          </t-form-item>
          <div class="test-submit-row">
            <t-button
              theme="primary"
              :loading="busy"
              :disabled="!testText.trim()"
              @click="runTest"
            >
              立即测试规则
            </t-button>
            <span class="hit-count-note">命中 {{ results.length }} 项</span>
          </div>
        </t-form>
      </t-card>

      <t-card title="命中结果" :bordered="true">
        <t-alert v-if="error" theme="error" :message="error" class="mb-12" />
        <div v-if="results.length" class="test-hits-list">
          <div v-for="finding in results" :key="finding.id" class="test-hit-card">
            <div class="test-hit-head">
              <strong>{{ finding.title }}</strong>
              <t-tag size="small" :theme="riskTagTheme[finding.risk_level]" variant="light">
                {{ riskLabel[finding.risk_level] }}
              </t-tag>
            </div>
            <small class="mono-code">{{ ruleIdentifier(finding.evidence.rule_id) }}</small>
            <p>{{ finding.detail }}</p>
          </div>
        </div>
        <t-empty v-else description="暂无命中结果，请在左侧输入文本并测试" />
      </t-card>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { RefreshIcon } from "tdesign-icons-vue-next";
import { useAuthStore } from "@/stores/auth";
import { useGovernanceStore } from "@/stores/governance";
import type { Finding } from "@/types";
import { riskLabel, riskTagTheme } from "@/utils/labels";
import { ruleDisplayId } from "@/utils/ruleDisplay";

const auth = useAuthStore();
const gov = useGovernanceStore();

const contractType = ref("auto");
const testText = ref("");
const results = ref<Finding[]>([]);
const busy = ref(false);
const error = ref("");

const typeOptions = computed(() => [
  { label: "自动识别", value: "auto" },
  ...gov.contractTypes.filter((o) => o.value !== "all"),
]);

function ruleIdentifier(ruleId: string | null | undefined): string {
  const rule = gov.rules.find((r) => r.id === ruleId);
  return rule ? ruleDisplayId(rule) : ruleId || "";
}

async function runTest(): Promise<void> {
  if (!testText.value.trim()) return;
  busy.value = true;
  error.value = "";
  results.value = [];
  try {
    results.value = await auth.client.testRules(testText.value, contractType.value);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "规则测试失败，请稍后重试";
  } finally {
    busy.value = false;
  }
}

onMounted(() => {
  if (!gov.rules.length) void gov.fetchCatalog();
});
</script>

<style scoped>
.test-controls-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
  align-items: start;
}

.test-submit-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.hit-count-note {
  font-size: 13px;
  color: var(--td-text-color-secondary);
}

.mb-12 {
  margin-bottom: 12px;
}

.test-hits-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.test-hit-card {
  padding: 10px 12px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
  background: var(--td-bg-color-secondarycontainer);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.test-hit-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.test-hit-card p {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--td-text-color-secondary);
}

@media (max-width: 900px) {
  .test-controls-grid {
    grid-template-columns: 1fr;
  }
}
</style>

<template>
  <div class="governance-tab-stack">
    <t-alert v-if="gov.realSampleError" theme="error" :message="gov.realSampleError" />

    <div class="samples-layout" :class="{ 'read-only': !gov.evaluationCanWrite }">
      <t-card
        v-if="gov.evaluationCanWrite"
        :title="editingId ? '编辑真实样本' : '登记真实样本'"
        :subtitle="editingId ? '保存后会重新脱敏并刷新验证结果。' : '登记脱敏后的真实合同片段，用于验证规则召回与误报压制。'"
        :bordered="true"
      >
        <template v-if="editingId" #actions>
          <t-button size="small" variant="text" @click="resetForm">取消编辑</t-button>
        </template>

        <t-form label-align="top">
          <t-form-item label="样本名称">
            <t-input v-model="name" placeholder="例如：技术服务合同 / 付款条款" />
          </t-form-item>

          <t-form-item label="合同文本">
            <t-textarea
              v-model="text"
              :autosize="{ minRows: 5, maxRows: 10 }"
              placeholder="粘贴真实合同片段，后端会脱敏后保存"
            />
          </t-form-item>

          <t-form-item label="样本审查视角">
            <t-radio-group v-model="perspective" variant="default-filled">
              <t-radio-button value="neutral">中立</t-radio-button>
              <t-radio-button value="party_a">甲方</t-radio-button>
              <t-radio-button value="party_b">乙方</t-radio-button>
            </t-radio-group>
          </t-form-item>

          <t-form-item label="搜索并筛选规则">
            <t-input
              v-model="ruleQuery"
              clearable
              placeholder="按规则名称、标识、ID 或依据搜索（输入后自动展开列表）"
              @change="onRuleQueryChange"
            />
            <small class="picker-hint">显示 {{ filteredRules.length }} / {{ gov.rules.length }} 条规则</small>
          </t-form-item>

          <t-collapse v-model="openPanels" class="rule-pick-collapse">
            <t-collapse-panel value="expected">
              <template #header>
                <span>期望命中规则（已选 {{ expectedIds.length }}）</span>
              </template>
              <div v-if="filteredRules.length" class="rule-checkbox-scroll">
                <t-checkbox-group :value="expectedIds" @change="onExpectedChange">
                  <div v-for="rule in filteredRules" :key="rule.id" class="rule-check-row">
                    <t-checkbox :value="rule.id">
                      <strong>{{ ruleDisplayName(rule) }}</strong>
                      <small class="check-meta">{{ ruleDisplayId(rule) }} · {{ riskText(rule.risk_level) }}</small>
                    </t-checkbox>
                  </div>
                </t-checkbox-group>
              </div>
              <t-empty v-else description="没有匹配的规则" />
            </t-collapse-panel>

            <t-collapse-panel value="mustNot">
              <template #header>
                <span>不应命中规则（已选 {{ mustNotIds.length }}）</span>
              </template>
              <div v-if="filteredRules.length" class="rule-checkbox-scroll">
                <t-checkbox-group :value="mustNotIds" @change="onMustNotChange">
                  <div v-for="rule in filteredRules" :key="`mn-${rule.id}`" class="rule-check-row">
                    <t-checkbox :value="rule.id">
                      <strong>{{ ruleDisplayName(rule) }}</strong>
                      <small class="check-meta">{{ ruleDisplayId(rule) }} · {{ riskText(rule.risk_level) }}</small>
                    </t-checkbox>
                  </div>
                </t-checkbox-group>
              </div>
              <t-empty v-else description="没有匹配的规则" />
            </t-collapse-panel>
          </t-collapse>

          <div class="sample-submit-row">
            <t-button theme="primary" :disabled="!text.trim()" @click="handleSaveSample">
              {{ editingId ? "保存样本" : "登记样本" }}
            </t-button>
            <t-button v-if="editingId" variant="outline" @click="resetForm">取消</t-button>
          </div>
        </t-form>
      </t-card>

      <t-card title="已登记真实样本" :bordered="true">
        <template #actions>
          <t-button variant="outline" size="small" :loading="gov.realSamplesRequest.refreshing" @click="gov.loadRealSamples()">
            <template #icon><RefreshIcon /></template>
            刷新
          </t-button>
        </template>

        <div class="samples-kpi-row">
          <div class="kpi-pill">
            <span>已加载样本</span>
            <strong>{{ gov.realSampleCards.length }}</strong>
          </div>
          <div class="kpi-pill">
            <span>真实样本召回</span>
            <strong>{{ gov.realSampleSummary ? formatPercent(gov.realSampleSummary.average_recall) : "-" }}</strong>
          </div>
        </div>

        <div v-if="gov.realSampleCards.length" class="samples-list">
          <div v-for="card in gov.realSampleCards" :key="card.sample.sample_id" class="sample-item-card">
            <div class="sample-item-head">
              <strong>{{ card.sample.name }}</strong>
              <t-tag
                v-if="card.result"
                size="small"
                :theme="card.result.passed ? 'success' : 'danger'"
                variant="light"
              >
                {{ card.result.passed ? "通过" : "失败" }}
              </t-tag>
            </div>

            <small class="sample-meta">
              {{ card.sample.source_label }} · {{ formatDate(card.sample.created_at) }} · {{ perspectiveLabel[card.sample.review_perspective] }}
              <template v-if="card.result"> · recall {{ formatPercent(card.result.recall) }}</template>
            </small>

            <t-tag
              size="small"
              :theme="card.provenance.verified ? 'success' : 'warning'"
              variant="light"
            >
              {{ card.provenance.label }}（{{ card.provenance.splitLabel }}）
            </t-tag>

            <p class="sample-excerpt">
              {{ card.sample.redacted_text.slice(0, 140) }}{{ card.sample.redacted_text.length > 140 ? "..." : "" }}
            </p>

            <div class="sample-tags-row">
              <t-tag size="small" variant="outline">期望 {{ card.sample.expected_rule_ids.length }}</t-tag>
              <t-tag size="small" variant="outline">禁止 {{ card.sample.must_not_hit.length }}</t-tag>
              <t-tag v-if="card.result" size="small" variant="light">漏报 {{ card.result.missed.length }}</t-tag>
              <t-tag v-if="card.result" size="small" variant="light">违规 {{ card.result.violations.length }}</t-tag>
            </div>

            <div class="sample-actions">
              <t-button
                v-if="gov.canVerifySample(card.sample)"
                size="small"
                variant="outline"
                theme="primary"
                :loading="gov.verifyBusyId === card.sample.sample_id"
                @click="gov.verifyRealSample(card.sample, 'validation')"
              >
                验证为验证集
              </t-button>
              <t-button
                v-if="gov.canVerifySample(card.sample)"
                size="small"
                variant="outline"
                theme="success"
                :loading="gov.verifyBusyId === card.sample.sample_id"
                @click="gov.verifyRealSample(card.sample, 'holdout')"
              >
                验证为留出集
              </t-button>
              <t-button
                v-if="gov.evaluationCanWrite"
                size="small"
                variant="text"
                @click="startEditSample(card.sample)"
              >
                编辑
              </t-button>
              <t-popconfirm
                v-if="gov.evaluationCanWrite"
                content="确认删除此真实样本？"
                theme="danger"
                @confirm="handleDeleteSample(card.sample.sample_id)"
              >
                <t-button size="small" theme="danger" variant="text">删除</t-button>
              </t-popconfirm>
            </div>

            <small v-if="gov.requiresIndependentVerifier(card.sample)" class="independent-note">
              当前账号是该标签快照的标注者，需由另一名评估管理员独立验证。
            </small>
          </div>
        </div>
        <t-empty v-else description="暂无真实样本" />

        <div v-if="gov.realSamplesHasMore" class="load-more-center">
          <t-button variant="outline" :loading="gov.realSamplesRequest.loadingMore" @click="gov.loadRealSamples(true)">
            加载更多样本
          </t-button>
        </div>
      </t-card>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { MessagePlugin, type CheckboxGroupValue } from "tdesign-vue-next";
import { RefreshIcon } from "tdesign-icons-vue-next";
import { useGovernanceStore } from "@/stores/governance";
import type { RealSample, ReviewPerspective } from "@/types";
import { formatDate, formatPercent } from "@/utils/format";
import { perspectiveLabel, riskText } from "@/utils/labels";
import { ruleDisplayId, ruleDisplayName } from "@/utils/ruleDisplay";

const gov = useGovernanceStore();

const editingId = ref<string | null>(null);
const name = ref("");
const text = ref("");
const perspective = ref<ReviewPerspective>("neutral");
const ruleQuery = ref("");
const expectedIds = ref<string[]>([]);
const mustNotIds = ref<string[]>([]);
const openPanels = ref<string[]>([]);

const filteredRules = computed(() => gov.searchPickerRules(ruleQuery.value));

function onRuleQueryChange(val: unknown): void {
  const query = typeof val === "string" ? val : "";
  if (query.trim()) {
    openPanels.value = ["expected", "mustNot"];
  }
}

function onExpectedChange(values: CheckboxGroupValue): void {
  const next = values.map(String);
  expectedIds.value = next;
  const set = new Set(next);
  mustNotIds.value = mustNotIds.value.filter((id) => !set.has(id));
}

function onMustNotChange(values: CheckboxGroupValue): void {
  const next = values.map(String);
  mustNotIds.value = next;
  const set = new Set(next);
  expectedIds.value = expectedIds.value.filter((id) => !set.has(id));
}

function resetForm(): void {
  editingId.value = null;
  name.value = "";
  text.value = "";
  perspective.value = "neutral";
  expectedIds.value = [];
  mustNotIds.value = [];
  ruleQuery.value = "";
  openPanels.value = [];
}

function startEditSample(sample: RealSample): void {
  editingId.value = sample.sample_id;
  name.value = sample.name;
  text.value = sample.redacted_text;
  perspective.value = sample.review_perspective;
  expectedIds.value = [...sample.expected_rule_ids];
  mustNotIds.value = [...sample.must_not_hit];
  openPanels.value = [];
}

async function handleSaveSample(): Promise<void> {
  const ok = await gov.saveRealSample(editingId.value, {
    name: name.value,
    text: text.value,
    expected_rule_ids: expectedIds.value,
    must_not_hit: mustNotIds.value,
    review_perspective: perspective.value,
  });
  if (ok) {
    MessagePlugin.success(editingId.value ? "样本更新成功" : "已登记真实样本");
    resetForm();
  }
}

async function handleDeleteSample(sampleId: string): Promise<void> {
  const ok = await gov.deleteRealSample(sampleId);
  if (ok) {
    if (editingId.value === sampleId) resetForm();
    MessagePlugin.success("已删除样本");
  }
}

onMounted(() => {
  void Promise.all([
    gov.rules.length ? Promise.resolve() : gov.fetchCatalog(),
    gov.loadRealSamples(),
  ]);
});
</script>

<style scoped>
.governance-tab-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.samples-layout {
  display: grid;
  grid-template-columns: 1fr 1.1fr;
  gap: 16px;
  align-items: start;
}

.samples-layout.read-only {
  grid-template-columns: 1fr;
}

.picker-hint {
  display: block;
  margin-top: 4px;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.rule-pick-collapse {
  margin-bottom: 14px;
}

.rule-checkbox-scroll {
  max-height: 220px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.rule-check-row {
  padding: 4px 0;
}

.check-meta {
  display: block;
  font-size: 11px;
  color: var(--td-text-color-secondary);
}

.sample-submit-row {
  display: flex;
  gap: 8px;
}

.samples-kpi-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  margin-bottom: 12px;
}

.kpi-pill {
  padding: 10px 12px;
  border-radius: var(--td-radius-default);
  background: var(--td-bg-color-secondarycontainer);
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.kpi-pill span {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.samples-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sample-item-card {
  padding: 12px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sample-item-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.sample-meta {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.sample-excerpt {
  margin: 0;
  font-size: 13px;
  color: var(--td-text-color-primary);
}

.sample-tags-row,
.sample-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.independent-note {
  font-size: 12px;
  color: var(--td-warning-color);
}

.load-more-center {
  margin-top: 12px;
  display: flex;
  justify-content: center;
}

@media (max-width: 960px) {
  .samples-layout {
    grid-template-columns: 1fr;
  }
}
</style>

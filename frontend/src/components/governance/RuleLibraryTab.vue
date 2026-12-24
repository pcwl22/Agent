<template>
  <div class="governance-tab-stack">
    <t-alert
      :theme="gov.ruleAccess.breakGlassArmed ? 'warning' : 'info'"
      :title="gov.ruleGovernanceTitle"
      :message="gov.ruleGovernanceDescription"
    >
      <template #operation>
        <t-space size="small">
          <t-button
            v-if="gov.ruleAccess.breakGlassAvailable && !gov.ruleAccess.localDevelopment"
            size="small"
            theme="danger"
            :variant="gov.breakGlassArmed ? 'base' : 'outline'"
            @click="gov.breakGlassArmed = !gov.breakGlassArmed"
          >
            {{ gov.breakGlassArmed ? "关闭紧急直改" : "启用紧急直改" }}
          </t-button>
          <t-button size="small" variant="outline" @click="versionDrawerOpen = true">
            版本历史 ({{ gov.ruleVersions.length }})
          </t-button>
          <t-button
            size="small"
            theme="primary"
            :disabled="!gov.ruleAccess.canSaveVersion"
            @click="handleSaveVersion"
          >
            保存版本
          </t-button>
        </t-space>
      </template>
    </t-alert>

    <div class="library-toolbar">
      <t-radio-group v-model="gov.scopeFilter" variant="default-filled" size="small">
        <t-radio-button value="all">全部规则</t-radio-button>
        <t-radio-button value="general">通用规则</t-radio-button>
        <t-radio-button value="dedicated">专属规则</t-radio-button>
      </t-radio-group>

      <t-select
        v-model="gov.contractTypeFilter"
        :options="contractTypeOptions"
        size="small"
        class="type-filter-select"
      />

      <t-input
        v-model="gov.ruleKeywordFilter"
        size="small"
        clearable
        placeholder="搜索规则名称、ID、依据..."
        class="keyword-filter-input"
      />

      <t-button variant="outline" size="small" :loading="gov.rulesLoading" @click="refreshAll">
        <template #icon><RefreshIcon /></template>
        刷新
      </t-button>
    </div>

    <t-table
      :data="gov.filteredRules"
      :columns="columns"
      row-key="id"
      table-layout="fixed"
      :loading="gov.rulesLoading"
      size="small"
      hover
      :pagination="{ defaultPageSize: 15, total: gov.filteredRules.length }"
      empty="当前筛选条件下暂无规则"
    >
      <template #name="{ row }">
        <div class="rule-name-cell">
          <strong>{{ ruleDisplayName(row) }}</strong>
          <small class="mono-code">{{ ruleDisplayId(row) }} · {{ categoryText(row.type) }}</small>
        </div>
      </template>

      <template #risk_level="{ row }">
        <t-tag size="small" :theme="riskTagTheme[row.risk_level as RiskLevel] ?? 'default'" variant="light">
          {{ riskText(row.risk_level) }}
        </t-tag>
      </template>

      <template #contract_types="{ row }">
        {{ contractTypeSummary(gov.contractTypes, row) }}
      </template>

      <template #enabled="{ row }">
        <t-switch
          :value="row.enabled"
          :disabled="!gov.ruleAccess.canDirectEdit"
          size="small"
          @change="onToggleRule(row.id, Boolean($event))"
        />
      </template>

      <template #actions="{ row }">
        <t-button size="small" variant="text" theme="primary" @click="openRuleDrawer(row)">
          {{ gov.ruleAccess.canDirectEdit ? "编辑配置" : "查看详情" }}
        </t-button>
      </template>
    </t-table>

    <t-drawer
      v-model:visible="editorDrawerOpen"
      size="540px"
      :header="gov.selectedRule ? `规则配置 · ${ruleDisplayName(gov.selectedRule)}` : '规则配置'"
      :footer="false"
    >
      <div v-if="gov.selectedRule" class="rule-editor-body">
        <t-alert v-if="gov.ruleEditError" theme="error" :message="gov.ruleEditError" />

        <t-form label-align="top">
          <t-form-item label="启停状态">
            <t-switch
              :value="gov.selectedRule.enabled"
              :disabled="!gov.ruleAccess.canDirectEdit"
              @change="onToggleRule(gov.selectedRule!.id, Boolean($event))"
            />
          </t-form-item>

          <t-form-item label="风险等级">
            <t-select
              :value="gov.selectedRule.risk_level"
              :disabled="!gov.ruleAccess.canDirectEdit"
              :options="riskSelectOptions"
              @change="gov.updateRule(gov.selectedRule!.id, { risk_level: String($event) })"
            />
          </t-form-item>

          <t-form-item label="修改建议">
            <t-textarea
              :value="gov.selectedRule.suggestion"
              :readonly="!gov.ruleAccess.canDirectEdit"
              :autosize="{ minRows: 3, maxRows: 8 }"
              @blur="onSuggestionBlur"
            />
          </t-form-item>

          <t-form-item label="适用合同类型（每行一个类型码，留空表示全部）">
            <t-textarea
              :value="(gov.selectedRule.contract_types ?? []).join('\n')"
              :readonly="!gov.ruleAccess.canDirectEdit"
              :autosize="{ minRows: 2, maxRows: 5 }"
              @blur="onContractTypesBlur"
            />
          </t-form-item>

          <t-form-item label="规则模式 / 关键词（每行一条）">
            <t-textarea
              :value="patternText(gov.selectedRule)"
              :readonly="!gov.ruleAccess.canDirectEdit"
              :autosize="{ minRows: 4, maxRows: 10 }"
              @blur="onPatternsBlur"
            />
          </t-form-item>
        </t-form>

        <t-divider />

        <div v-if="gov.ruleAccess.canDirectEdit" class="danger-zone">
          <div>
            <strong>从运行时移除此规则</strong>
            <small>保存新版本后可留档，历史版本支持回滚恢复。</small>
          </div>
          <t-popconfirm content="确认从当前运行时规则库删除此规则？" theme="danger" @confirm="handleDeleteRule">
            <t-button theme="danger" variant="outline" size="small">删除规则</t-button>
          </t-popconfirm>
        </div>
      </div>
    </t-drawer>

    <t-drawer
      v-model:visible="versionDrawerOpen"
      size="580px"
      header="规则版本历史与差异"
      :footer="false"
    >
      <div class="version-drawer-body">
        <t-alert v-if="gov.ruleVersionNotice" theme="success" :message="gov.ruleVersionNotice" />
        <t-alert v-if="gov.ruleVersionError" theme="error" :message="gov.ruleVersionError" />

        <div v-for="(ver, index) in gov.ruleVersions" :key="ver.version_id" class="version-card">
          <div class="version-head">
            <div>
              <strong class="mono-code">{{ ver.version_id }}</strong>
              <t-tag v-if="index === 0" size="small" theme="success" variant="light">当前最新</t-tag>
            </div>
            <small>{{ ver.rule_count }} 条规则 · {{ formatDate(ver.created_at) }}</small>
          </div>
          <p class="version-msg">{{ ver.message }}</p>

          <div v-if="index === 0 && gov.latestVersionDiff" class="version-diff-box">
            <strong>与上一版本对比：</strong>
            <span>新增 {{ gov.latestVersionDiff.summary.added }} · 删除 {{ gov.latestVersionDiff.summary.removed }} · 修改 {{ gov.latestVersionDiff.summary.modified }}</span>
          </div>

          <div class="version-actions">
            <t-button
              size="small"
              variant="outline"
              :disabled="!gov.ruleAccess.canDirectEdit"
              @click="gov.rollbackRuleVersion(ver.version_id)"
            >
              回滚到此版本
            </t-button>
            <t-popconfirm
              content="确认删除此历史版本快照？"
              theme="danger"
              @confirm="gov.deleteRuleVersion(ver.version_id)"
            >
              <t-button size="small" theme="danger" variant="text" :disabled="!gov.ruleAccess.canDirectEdit">
                删除
              </t-button>
            </t-popconfirm>
          </div>
        </div>

        <t-empty v-if="!gov.ruleVersions.length" description="暂无已保存版本" />
        <t-button
          v-if="gov.ruleVersionsHasMore"
          variant="outline"
          block
          :loading="gov.ruleVersionsRequest.loadingMore"
          @click="gov.loadRuleVersions(true)"
        >
          加载更多版本
        </t-button>
      </div>
    </t-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { MessagePlugin, type TextareaValue } from "tdesign-vue-next";
import { RefreshIcon } from "tdesign-icons-vue-next";
import { useGovernanceStore } from "@/stores/governance";
import type { RiskLevel, RuleItem } from "@/types";
import { formatDate } from "@/utils/format";
import { riskTagTheme, riskText } from "@/utils/labels";
import { categoryText, contractTypeSummary, ruleDisplayId, ruleDisplayName } from "@/utils/ruleDisplay";

const gov = useGovernanceStore();
const editorDrawerOpen = ref(false);
const versionDrawerOpen = ref(false);

const columns = [
  { colKey: "name", title: "规则名称 / ID", ellipsis: true, minWidth: 190 },
  { colKey: "risk_level", title: "风险等级", width: 90 },
  { colKey: "contract_types", title: "适用类型", ellipsis: true, minWidth: 130 },
  { colKey: "enabled", title: "启用状态", width: 84 },
  { colKey: "actions", title: "操作", width: 100, fixed: "right" as const },
];

const riskSelectOptions = [
  { label: "高危", value: "high" },
  { label: "中危", value: "medium" },
  { label: "低危", value: "low" },
  { label: "提示", value: "info" },
];

const contractTypeOptions = computed(() =>
  gov.contractTypeClassifications.map((item) => ({
    label: `${item.label} (${item.count})`,
    value: item.value,
  })),
);

function patternText(rule: RuleItem): string {
  return rule.type === "presence" ? rule.keywords.join("\n") : rule.any_of.join("\n");
}

function openRuleDrawer(rule: RuleItem): void {
  gov.selectedRuleId = rule.id;
  editorDrawerOpen.value = true;
}

async function onToggleRule(ruleId: string, enabled: boolean): Promise<void> {
  const ok = await gov.updateRule(ruleId, { enabled });
  if (ok) MessagePlugin.success(enabled ? "规则已启用" : "规则已停用");
}

function splitLines(val: string): string[] {
  return val
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
}

async function onSuggestionBlur(val: TextareaValue): Promise<void> {
  const text = String(val ?? "");
  if (!gov.selectedRule || !gov.ruleAccess.canDirectEdit) return;
  if (text !== gov.selectedRule.suggestion) {
    await gov.updateRule(gov.selectedRule.id, { suggestion: text });
  }
}

async function onContractTypesBlur(val: TextareaValue): Promise<void> {
  if (!gov.selectedRule || !gov.ruleAccess.canDirectEdit) return;
  await gov.updateRule(gov.selectedRule.id, { contract_types: splitLines(String(val ?? "")) });
}

async function onPatternsBlur(val: TextareaValue): Promise<void> {
  if (!gov.selectedRule || !gov.ruleAccess.canDirectEdit) return;
  const lines = splitLines(String(val ?? ""));
  if (gov.selectedRule.type === "presence") {
    await gov.updateRule(gov.selectedRule.id, { keywords: lines });
  } else {
    await gov.updateRule(gov.selectedRule.id, { any_of: lines });
  }
}

async function handleDeleteRule(): Promise<void> {
  if (!gov.selectedRule) return;
  const ok = await gov.deleteRule(gov.selectedRule.id);
  if (ok) {
    editorDrawerOpen.value = false;
    MessagePlugin.success("规则已从当前运行时移除");
  }
}

async function handleSaveVersion(): Promise<void> {
  const ok = await gov.saveRuleVersion();
  if (ok) MessagePlugin.success("已保存当前规则版本快照");
}

async function refreshAll(): Promise<void> {
  await Promise.all([gov.fetchCatalog(), gov.loadRuleVersions()]);
}

onMounted(() => {
  void refreshAll();
});
</script>

<style scoped>
.governance-tab-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.library-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.type-filter-select {
  width: 180px;
}

.keyword-filter-input {
  flex: 1;
  min-width: 180px;
}

.rule-name-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.rule-name-cell small {
  color: var(--td-text-color-secondary);
}

.rule-editor-body,
.version-drawer-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.danger-zone {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 12px;
  border-radius: var(--td-radius-default);
  background: var(--risk-high-bg);
  border: 1px solid var(--risk-high-border);
}

.danger-zone small {
  display: block;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.version-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
}

.version-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.version-head > div {
  display: flex;
  align-items: center;
  gap: 8px;
}

.version-msg {
  margin: 0;
  font-size: 13px;
}

.version-diff-box {
  padding: 6px 10px;
  border-radius: 4px;
  background: var(--td-bg-color-secondarycontainer);
  font-size: 12px;
}

.version-actions {
  display: flex;
  gap: 8px;
}
</style>

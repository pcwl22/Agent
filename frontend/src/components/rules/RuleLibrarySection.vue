<template>
  <section class="subsection-panel">
    <div class="panel-head compact">
      <div>
        <h4>规则库管理</h4>
        <p>按通用/专属和合同类型筛选运行时规则，支持启停和编辑建议；当前规则库以中文合同规则为主。</p>
      </div>
      <div class="inline-actions">
        <button class="outline-icon-button" type="button" @click="emit('refresh-rules')">刷新</button>
        <button
          class="outline-icon-button"
          type="button"
          :disabled="!ruleAccess.canSaveVersion"
          :title="ruleAccess.canSaveVersion ? '保存当前运行时规则版本' : '当前身份没有规则版本写入权限'"
          @click="emit('save-version')"
        >
          保存版本
        </button>
      </div>
    </div>

    <section
      class="rule-governance-banner"
      :class="{
        local: ruleAccess.localDevelopment,
        armed: ruleAccess.breakGlassArmed,
        locked: !ruleAccess.canDirectEdit,
      }"
      role="status"
    >
      <div>
        <strong>{{ ruleGovernanceTitle }}</strong>
        <p>{{ ruleGovernanceDescription }}</p>
      </div>
      <div class="inline-actions">
        <button
          v-if="ruleAccess.breakGlassAvailable && !ruleAccess.localDevelopment"
          class="ghost-button danger"
          type="button"
          :aria-pressed="breakGlassArmed"
          @click="emit('toggle-break-glass')"
        >
          {{ breakGlassArmed ? "关闭紧急直改" : "启用紧急直改" }}
        </button>
        <button class="ghost-button" type="button" @click="emit('navigate-section', 'feedback')">
          前往人工反馈
        </button>
        <button class="ghost-button" type="button" @click="emit('navigate-section', 'candidates')">
          查看候选队列
        </button>
      </div>
    </section>

    <div class="rules-workspace">
      <div class="rule-list-panel">
        <div class="rule-language-filter" role="radiogroup" aria-label="规则范围筛选">
          <button
            v-for="option in scopeOptions"
            :key="option.value"
            :class="{ active: ruleScopeFilter === option.value }"
            type="button"
            role="radio"
            :aria-checked="ruleScopeFilter === option.value"
            @click="emit('update:rule-scope-filter', option.value)"
          >
            {{ option.label }}
          </button>
        </div>
        <div class="rule-type-classifier" aria-label="合同类型分类">
          <button
            v-for="item in contractTypeClassifications"
            :key="item.value"
            :class="{ active: ruleContractTypeFilter === item.value }"
            type="button"
            @click="emit('update:rule-contract-type-filter', item.value)"
          >
            <span>{{ item.label }}</span>
            <strong>{{ item.count }} 条</strong>
          </button>
        </div>
        <button
          v-for="rule in filteredRules"
          :key="rule.id"
          :class="['rule-row', { active: selectedRule?.id === rule.id, disabled: !rule.enabled }]"
          type="button"
          @click="emit('select-rule', rule.id)"
        >
          <span>{{ ruleListMeta(rule) }}</span>
          <strong>{{ ruleDisplayName(rule) }}</strong>
          <small>{{ categoryText(rule.type) }} / {{ contractTypeSummary(contractTypes, rule) }} / {{ riskText(rule.risk_level) }}</small>
        </button>
        <section v-if="!filteredRules.length" class="empty-results">当前筛选条件下暂无规则。</section>
      </div>

      <RuleEditorPanel
        v-if="selectedRule"
        :rule="selectedRule"
        :contract-types="contractTypes"
        :can-direct-edit="ruleAccess.canDirectEdit"
        :error="ruleEditError"
        :pending-delete-id="pendingDeleteRuleId"
        @update:enabled="emit('update-enabled', $event)"
        @update:risk-level="emit('update-risk-level', $event)"
        @update:suggestion="emit('update-suggestion', $event)"
        @update:contract-types="emit('update-contract-types', $event)"
        @update:patterns="emit('update-patterns', $event)"
        @update:pending-delete-id="emit('update:pending-delete-rule-id', $event)"
        @delete="emit('delete-rule')"
      />
    </div>

    <RuleVersionHistory
      :versions="ruleVersions"
      :has-more="ruleVersionsHasMore"
      :loading-more="ruleVersionsLoadingMore"
      :latest-version-diff="latestVersionDiff"
      :notice="ruleVersionNotice"
      :error="ruleVersionError"
      :pending-delete-version-id="pendingDeleteRuleVersionId"
      :can-direct-edit="ruleAccess.canDirectEdit"
      @refresh="emit('refresh-versions')"
      @load-more="emit('load-more-versions')"
      @rollback="emit('rollback-version', $event)"
      @delete="emit('delete-version', $event)"
      @update:pending-delete-version-id="emit('update:pending-delete-version-id', $event)"
    />
  </section>
</template>

<script setup lang="ts">
import { categoryText, ruleDisplayName } from "../../ruleDisplay";
import { riskText } from "../../labels";
import type { ContractTypeOption, RuleItem, RuleVersion, RuleVersionDiff } from "../../types";
import type { RuleAccess } from "../../ruleAccess";
import RuleEditorPanel from "./RuleEditorPanel.vue";
import RuleVersionHistory from "./RuleVersionHistory.vue";
import { contractTypeSummary, ruleListMeta } from "./rulePresentation";

defineProps<{
  ruleAccess: RuleAccess;
  ruleGovernanceTitle: string;
  ruleGovernanceDescription: string;
  breakGlassArmed: boolean;
  scopeOptions: Array<{ label: string; value: "all" | "general" | "dedicated" }>;
  contractTypeClassifications: Array<ContractTypeOption & { count: number }>;
  filteredRules: RuleItem[];
  selectedRule: RuleItem | null;
  ruleScopeFilter: "all" | "general" | "dedicated";
  ruleContractTypeFilter: string;
  contractTypes: ContractTypeOption[];
  ruleEditError: string;
  pendingDeleteRuleId: string | null;
  ruleVersions: RuleVersion[];
  ruleVersionsHasMore: boolean;
  ruleVersionsLoadingMore: boolean;
  latestVersionDiff: RuleVersionDiff | null;
  ruleVersionNotice: string;
  ruleVersionError: string;
  pendingDeleteRuleVersionId: string | null;
}>();

const emit = defineEmits<{
  "refresh-rules": [];
  "save-version": [];
  "toggle-break-glass": [];
  "navigate-section": [section: "candidates" | "feedback"];
  "update:rule-scope-filter": [value: "all" | "general" | "dedicated"];
  "update:rule-contract-type-filter": [value: string];
  "select-rule": [ruleId: string];
  "update-enabled": [value: boolean];
  "update-risk-level": [value: string];
  "update-suggestion": [value: string];
  "update-contract-types": [value: string[]];
  "update-patterns": [value: string[]];
  "update:pending-delete-rule-id": [value: string | null];
  "delete-rule": [];
  "refresh-versions": [];
  "load-more-versions": [];
  "rollback-version": [versionId: string];
  "delete-version": [versionId: string];
  "update:pending-delete-version-id": [value: string | null];
}>();
</script>

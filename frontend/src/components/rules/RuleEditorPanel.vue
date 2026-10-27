<template>
  <div v-if="rule" class="rule-editor">
    <div class="rule-editor-head">
      <div>
        <strong>{{ ruleDisplayName(rule) }}</strong>
        <small>{{ ruleEditorMeta(contractTypes, rule) }}</small>
      </div>
      <label class="switch-line">
        <input
          type="checkbox"
          :checked="rule.enabled"
          :disabled="!canDirectEdit"
          @change="emit('update:enabled', checked($event))"
        />
        <span>{{ rule.enabled ? "已启用" : "已停用" }}</span>
      </label>
    </div>

    <label>
      风险等级
      <select
        :value="rule.risk_level"
        :disabled="!canDirectEdit"
        @change="emit('update:risk-level', inputValue($event))"
      >
        <option value="high">高危</option>
        <option value="medium">中危</option>
        <option value="low">低危</option>
        <option value="info">提示</option>
      </select>
    </label>
    <label>
      修改建议
      <textarea
        :value="rule.suggestion"
        rows="4"
        :readonly="!canDirectEdit"
        @change="emit('update:suggestion', inputValue($event))"
      ></textarea>
    </label>
    <label>
      适用合同类型
      <textarea
        :value="contractTypeText(rule)"
        rows="2"
        :readonly="!canDirectEdit"
        placeholder="留空表示全部合同；每行一个类型码"
        @change="emit('update:contract-types', lines($event))"
      ></textarea>
    </label>
    <label>
      规则模式 / 关键词
      <textarea
        :value="patternText(rule)"
        rows="5"
        :readonly="!canDirectEdit"
        @change="emit('update:patterns', lines($event))"
      ></textarea>
    </label>
    <small class="reference">当前编辑为运行时配置，不会直接写回 YAML 文件。</small>
    <section v-if="error" class="notice error" role="alert">{{ error }}</section>
    <div v-if="canDirectEdit" class="rule-danger-zone">
      <div>
        <strong>删除规则</strong>
        <small>从当前运行时规则库移除此规则；保存版本后可作为新版本记录，旧版本仍可回滚。</small>
      </div>
      <template v-if="pendingDeleteId === rule.id">
        <button class="text-button danger" type="button" @click="emit('delete')">确认删除</button>
        <button class="text-button" type="button" @click="emit('update:pending-delete-id', null)">取消</button>
      </template>
      <button
        v-else
        class="ghost-button danger"
        type="button"
        @click="emit('update:pending-delete-id', rule.id)"
      >
        删除规则
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { ContractTypeOption, RuleItem } from "../../types";
import { ruleDisplayName } from "../../ruleDisplay";
import { ruleEditorMeta } from "./rulePresentation";

defineProps<{
  rule: RuleItem;
  contractTypes: ContractTypeOption[];
  canDirectEdit: boolean;
  error: string;
  pendingDeleteId: string | null;
}>();

const emit = defineEmits<{
  "update:enabled": [value: boolean];
  "update:risk-level": [value: string];
  "update:suggestion": [value: string];
  "update:contract-types": [value: string[]];
  "update:patterns": [value: string[]];
  "update:pending-delete-id": [value: string | null];
  delete: [];
}>();

function inputValue(event: Event): string {
  return (event.target as HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement).value;
}

function checked(event: Event): boolean {
  return (event.target as HTMLInputElement).checked;
}

function lines(event: Event): string[] {
  return inputValue(event)
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

function patternText(rule: RuleItem): string {
  return rule.type === "presence" ? rule.keywords.join("\n") : rule.any_of.join("\n");
}

function contractTypeText(rule: RuleItem): string {
  return (rule.contract_types ?? []).join("\n");
}
</script>

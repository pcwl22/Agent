<template>
  <div class="rule-test-panel">
    <div class="rule-editor-head">
      <div>
        <strong>规则版本</strong>
        <small>保存当前运行时配置，必要时回滚或删除旧版本。</small>
      </div>
      <button class="text-button" type="button" @click="emit('refresh')">刷新版本</button>
    </div>
    <section v-if="notice" class="notice" role="status">{{ notice }}</section>
    <section v-if="error" class="notice error" role="alert">{{ error }}</section>
    <div class="test-result-list">
      <article
        v-for="(version, index) in versions"
        :key="version.version_id"
        :class="['test-result-card', 'rule-version-card', { latest: index === 0 }]"
      >
        <div class="rule-version-title">
          <strong>{{ version.version_id }}</strong>
          <span v-if="index === 0" class="status-pill succeeded">最新版本</span>
        </div>
        <small>{{ version.rule_count }} 条规则 / {{ formatDate(version.created_at) }}</small>
        <p>{{ version.message }}</p>
        <div
          v-if="index === 0 && latestVersionDiff"
          class="rule-version-diff"
          aria-label="最新规则版本差异"
        >
          <div class="rule-version-diff-head">
            <strong>与上一版本对比</strong>
            <small v-if="latestVersionDiff.base_version_id" class="version-diff-route">
              {{ latestVersionDiff.target_version_id }} <ArrowLeft :size="13" aria-hidden="true" /> {{ latestVersionDiff.base_version_id }}
            </small>
            <small v-else>暂无上一版本可对比</small>
          </div>
          <div class="sample-rule-tags">
            <span class="diff-added">新增 {{ latestVersionDiff.summary.added }}</span>
            <span class="diff-removed">删除 {{ latestVersionDiff.summary.removed }}</span>
            <span class="diff-modified">修改 {{ latestVersionDiff.summary.modified }}</span>
          </div>
          <div
            v-if="latestVersionDiff.added.length || latestVersionDiff.removed.length || latestVersionDiff.modified.length"
            class="rule-version-diff-list"
          >
            <span v-for="rule in latestVersionDiff.added.slice(0, 4)" :key="`add-${rule.rule_id}`" class="diff-added">
              新增 {{ rule.name }}
            </span>
            <span v-for="rule in latestVersionDiff.removed.slice(0, 4)" :key="`remove-${rule.rule_id}`" class="diff-removed">
              删除 {{ rule.name }}
            </span>
            <span v-for="rule in latestVersionDiff.modified.slice(0, 4)" :key="`modify-${rule.rule_id}`" class="diff-modified">
              修改 {{ rule.name }}：{{ rule.fields.map(ruleFieldText).join("、") }}
            </span>
          </div>
          <small v-else class="reference">最新版本与上一版本没有规则差异。</small>
        </div>
        <div class="rule-version-actions">
          <button
            class="ghost-button"
            type="button"
            :disabled="!canDirectEdit"
            :title="canDirectEdit ? '紧急回滚运行时规则' : '需要启用规则 break-glass 权限'"
            @click="emit('rollback', version.version_id)"
          >
            回滚到此版本
          </button>
          <template v-if="pendingDeleteVersionId === version.version_id">
            <button class="text-button danger" type="button" @click="emit('delete', version.version_id)">确认删除</button>
            <button class="text-button" type="button" @click="emit('update:pending-delete-version-id', null)">取消</button>
          </template>
          <button
            v-else
            class="text-button danger"
            type="button"
            :disabled="!canDirectEdit"
            @click="emit('update:pending-delete-version-id', version.version_id)"
          >
            删除
          </button>
        </div>
      </article>
      <section v-if="!versions.length" class="empty-results">暂无已保存版本。</section>
      <button
        v-if="hasMore"
        class="ghost-button"
        type="button"
        :disabled="loadingMore"
        @click="emit('load-more')"
      >
        加载更多版本
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ArrowLeft } from "@lucide/vue";

import { formatDate } from "../../utils";
import type { RuleVersion, RuleVersionDiff } from "../../types";
import { ruleFieldText } from "./rulePresentation";

defineProps<{
  versions: RuleVersion[];
  hasMore: boolean;
  loadingMore: boolean;
  latestVersionDiff: RuleVersionDiff | null;
  notice: string;
  error: string;
  pendingDeleteVersionId: string | null;
  canDirectEdit: boolean;
}>();

const emit = defineEmits<{
  refresh: [];
  "load-more": [];
  rollback: [versionId: string];
  delete: [versionId: string];
  "update:pending-delete-version-id": [value: string | null];
}>();
</script>

<template>
  <section class="subsection-panel">
    <div class="panel-head compact">
      <div>
        <h4>覆盖矩阵</h4>
        <p>按风险主题实时检测当前规则、真实样本和人工反馈状态。</p>
        <small v-if="lastChecked" class="reference">最近检测：{{ formatDate(lastChecked) }}</small>
      </div>
      <div class="inline-actions">
        <button class="outline-icon-button" type="button" :disabled="refreshing" @click="$emit('refresh')">
          {{ refreshing ? "检测中" : "刷新检测" }}
        </button>
      </div>
    </div>
    <section v-if="error" class="notice error" role="alert">{{ error }}</section>

    <div class="coverage-table" role="table" aria-label="规则覆盖矩阵">
      <div class="coverage-row header" role="row">
        <span role="columnheader">风险主题</span><span role="columnheader">当前来源</span>
        <span role="columnheader">覆盖状态</span><span role="columnheader">优先级</span>
        <span role="columnheader">下一步</span>
      </div>
      <div v-for="row in rows" :key="row.topic" class="coverage-row" role="row">
        <strong role="cell">{{ row.topic }}</strong>
        <span role="cell">{{ row.source }}</span>
        <span role="cell"><mark :class="row.levelClass">{{ row.level }}</mark></span>
        <span role="cell"><mark :class="row.priorityClass">{{ row.priority }}</mark></span>
        <span role="cell">{{ row.next }}</span>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { formatDate } from "../../utils";

interface CoverageRow {
  topic: string;
  source: string;
  level: string;
  levelClass: string;
  priority: string;
  priorityClass: string;
  next: string;
}

defineProps<{
  rows: CoverageRow[];
  refreshing: boolean;
  error: string;
  lastChecked: string;
}>();

defineEmits<{ refresh: [] }>();
</script>

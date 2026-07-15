<template>
  <section class="subsection-panel">
    <div class="panel-head compact">
      <div>
        <h4>评估仪表盘</h4>
        <p>持续观察样本集召回、漏报、违规命中和规则稳定性。</p>
      </div>
      <div class="inline-actions">
        <button class="outline-icon-button" type="button" :disabled="refreshing" @click="$emit('refresh', canWrite)">
          {{ canWrite ? "刷新并记录" : "刷新预览" }}
        </button>
        <button class="ghost-button" type="button" :disabled="refreshing || !canWrite" @click="$emit('reset')">
          重置趋势
        </button>
      </div>
    </div>
    <section v-if="notice" class="notice success">{{ notice }}</section>
    <section v-if="error" class="notice error" role="alert">{{ error }}</section>

    <div v-if="evaluation" class="evaluation-grid">
      <article class="mini-metric">
        <span>平均召回率</span>
        <strong>{{ formatPercent(evaluation.average_recall) }}</strong>
        <small>{{ evaluation.passed }} / {{ evaluation.cases }} 个样本通过</small>
      </article>
      <article class="mini-metric">
        <span>漏报</span>
        <strong>{{ evaluation.missed }}</strong>
        <small>期望命中但未命中</small>
      </article>
      <article class="mini-metric">
        <span>违规命中</span>
        <strong>{{ evaluation.violations }}</strong>
        <small>不应命中的规则</small>
      </article>
    </div>

    <details class="fold-panel">
      <summary>评估趋势与用例明细</summary>
      <div v-if="evaluation?.trend.length" class="eval-case-list">
        <article v-for="run in evaluation.trend" :key="run.created_at" class="eval-case-card">
          <div>
            <strong>{{ formatDate(run.created_at) }}</strong>
            <span :class="['status-pill', run.failed ? 'failed' : 'succeeded']">{{ run.failed ? "存在失败" : "全部通过" }}</span>
          </div>
          <meter min="0" max="1" :value="run.average_recall"></meter>
          <small>{{ run.cases }} 样本 / recall {{ formatPercent(run.average_recall) }} / 漏报 {{ run.missed }} / 违规 {{ run.violations }}</small>
        </article>
      </div>
      <section v-else class="empty-results">暂无趋势记录。</section>

      <div v-if="evaluation" class="eval-case-list">
        <article v-for="item in evaluation.results" :key="item.file" class="eval-case-card">
          <div>
            <strong>{{ item.file }}</strong>
            <span :class="['status-pill', item.passed ? 'succeeded' : 'failed']">{{ item.passed ? "通过" : "失败" }}</span>
          </div>
          <meter min="0" max="1" :value="item.recall"></meter>
          <small>recall {{ formatPercent(item.recall) }} / 漏报 {{ item.missed.length }} / 违规 {{ item.violations.length }} / 未标注命中 {{ item.unexpected.length }}</small>
        </article>
      </div>
    </details>
  </section>
</template>

<script setup lang="ts">
import type { EvaluationSummary } from "../../types";
import { formatDate, formatPercent } from "../../utils";

defineProps<{
  evaluation: EvaluationSummary | null;
  refreshing: boolean;
  notice: string;
  error: string;
  canWrite: boolean;
}>();

defineEmits<{
  refresh: [record: boolean];
  reset: [];
}>();
</script>

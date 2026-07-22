<template>
  <section class="subsection-panel">
    <div class="panel-head compact">
      <div>
        <h4>规则候选队列</h4>
        <p>查看由人工反馈沉淀出的规则候选；候选必须进入迭代控制台完成隔离评估、质量门禁和审批后才能晋级。</p>
      </div>
      <button class="outline-icon-button" type="button" @click="$emit('refresh')">刷新</button>
    </div>
    <section v-if="notice" class="notice" role="status">{{ notice }}</section>
    <section v-if="error" class="notice error" role="alert">{{ error }}</section>

    <div v-if="candidates.length" class="candidate-queue">
      <article v-for="candidate in candidates" :key="candidate.candidate_id" class="candidate-card">
        <div class="feedback-card-head">
          <div>
            <strong>{{ candidate.title }}</strong>
            <small>{{ candidate.candidate_id }} / {{ candidate.rule_id }}</small>
          </div>
          <span :class="['feedback-priority', candidate.priority]">{{ priorityText(candidate.priority) }}</span>
        </div>
        <div class="candidate-meta">
          <span>{{ actionText(candidate.action) }}</span>
          <span>{{ statusText(candidate.status) }}</span>
          <span>{{ formatDate(candidate.created_at) }}</span>
        </div>
        <p>{{ candidate.recommendation }}</p>
        <div v-if="candidate.examples.length" class="candidate-examples">
          <strong>样例片段</strong>
          <blockquote v-for="example in candidate.examples.slice(0, 3)" :key="example">
            {{ example }}
          </blockquote>
        </div>
        <section v-else class="empty-results compact">暂无样例片段。</section>
        <div class="candidate-provenance-note">
          <strong>训练证据</strong>
          <span>内容指纹 {{ candidate.example_fingerprints.length }} 条 · 来源引用 {{ candidate.source_refs.length }} 条</span>
          <small>这些证据用于生成候选，不计入本候选质量门禁；同源真实样本会被隔离评估排除。</small>
        </div>
        <div class="candidate-actions">
          <button
            class="primary-button"
            type="button"
            :disabled="!canEvaluate || candidate.status !== 'open' || busyId === candidate.candidate_id"
            @click="$emit('open-iteration', candidate)"
          >
            {{ busyId === candidate.candidate_id ? "正在创建迭代..." : "前往迭代控制台评估" }}
          </button>
          <button
            class="ghost-button"
            type="button"
            :disabled="!canWrite || candidate.status !== 'open' || busyId === candidate.candidate_id"
            @click="$emit('reject', candidate)"
          >
            驳回
          </button>
        </div>
      </article>
    </div>
    <section v-else class="empty-results">暂无规则候选。请先在人工反馈沉淀中点击“转规则候选”。</section>
    <button v-if="hasMore" class="ghost-button" type="button" :disabled="loadingMore" @click="$emit('load-more')">
      加载更多候选
    </button>
  </section>
</template>

<script setup lang="ts">
import type { RuleCandidateItem, RuleImprovementItem } from "../../types";
import { formatDate } from "../../utils";

defineProps<{
  candidates: RuleCandidateItem[];
  notice: string;
  error: string;
  busyId: string | null;
  canWrite: boolean;
  canEvaluate: boolean;
  hasMore: boolean;
  loadingMore: boolean;
}>();

defineEmits<{
  refresh: [];
  "load-more": [];
  "open-iteration": [candidate: RuleCandidateItem];
  reject: [candidate: RuleCandidateItem];
}>();

function priorityText(priority: RuleImprovementItem["priority"]): string {
  return { high: "高优先级", medium: "中优先级", low: "低优先级" }[priority];
}

function actionText(action: RuleImprovementItem["action"]): string {
  return {
    narrow: "收窄误报",
    promote: "沉淀样本",
    review: "集中审查",
    observe: "继续观察",
  }[action];
}

function statusText(status: RuleCandidateItem["status"]): string {
  return { open: "待评审", accepted: "已采纳", rejected: "已驳回" }[status];
}
</script>

<template>
  <div class="governance-tab-stack">
    <div class="section-header-bar">
      <div>
        <strong>规则候选队列</strong>
        <small>候选必须进入迭代控制台完成隔离评估、质量门禁和审批后才能晋级。</small>
      </div>
      <t-button variant="outline" size="small" :loading="gov.candidatesRequest.refreshing" @click="gov.loadRuleCandidates()">
        <template #icon><RefreshIcon /></template>
        刷新队列
      </t-button>
    </div>

    <t-alert v-if="gov.candidateNotice" theme="success" :message="gov.candidateNotice" />
    <t-alert v-if="gov.candidateError" theme="error" :message="gov.candidateError" />

    <div v-if="gov.candidates.length" class="candidates-grid">
      <t-card v-for="c in gov.candidates" :key="c.candidate_id" :bordered="true" size="small">
        <template #header>
          <div class="cand-head">
            <div>
              <strong>{{ c.title }}</strong>
              <small class="mono-code">{{ c.candidate_id }} · {{ c.rule_id }}</small>
            </div>
            <t-tag size="small" :theme="c.priority === 'high' ? 'danger' : 'warning'" variant="light">
              {{ priorityLabel[c.priority] }}
            </t-tag>
          </div>
        </template>

        <div class="cand-body">
          <div class="cand-meta-tags">
            <t-tag size="small" variant="outline">{{ actionLabel[c.action] }}</t-tag>
            <t-tag size="small" variant="light">{{ statusLabel[c.status] }}</t-tag>
            <small>{{ formatDate(c.created_at) }}</small>
          </div>

          <p class="cand-rec">{{ c.recommendation }}</p>

          <div v-if="c.examples.length" class="cand-examples">
            <blockquote v-for="ex in c.examples.slice(0, 3)" :key="ex">{{ ex }}</blockquote>
          </div>

          <div class="cand-provenance">
            <small>
              训练证据：内容指纹 {{ c.example_fingerprints.length }} 条 · 来源引用 {{ c.source_refs.length }} 条
              （同源真实样本将在隔离评估中自动排除）
            </small>
          </div>

          <div class="cand-actions">
            <t-button
              theme="primary"
              size="small"
              :disabled="!gov.ruleAccess.canEvaluateCandidate || c.status !== 'open'"
              :loading="gov.candidateBusyId === c.candidate_id"
              @click="openInIteration(c.candidate_id)"
            >
              前往迭代控制台评估
            </t-button>
            <t-button
              variant="outline"
              theme="danger"
              size="small"
              :disabled="!gov.evaluationCanWrite || c.status !== 'open' || gov.candidateBusyId === c.candidate_id"
              @click="gov.rejectCandidate(c.candidate_id)"
            >
              驳回
            </t-button>
          </div>
        </div>
      </t-card>
    </div>
    <t-empty v-else description="暂无规则候选，可从「人工反馈」页面将规则沉淀为候选。" />

    <div v-if="gov.candidatesHasMore" class="load-more-center">
      <t-button variant="outline" :loading="gov.candidatesRequest.loadingMore" @click="gov.loadRuleCandidates(true)">
        加载更多候选
      </t-button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted } from "vue";
import { useRouter } from "vue-router";
import { RefreshIcon } from "tdesign-icons-vue-next";
import { useGovernanceStore } from "@/stores/governance";
import type { RuleCandidateItem, RuleImprovementItem } from "@/types";
import { formatDate } from "@/utils/format";

const router = useRouter();
const gov = useGovernanceStore();

const priorityLabel: Record<RuleImprovementItem["priority"], string> = {
  high: "高优先级",
  medium: "中优先级",
  low: "低优先级",
};

const actionLabel: Record<RuleImprovementItem["action"], string> = {
  narrow: "收窄误报",
  promote: "沉淀样本",
  review: "集中审查",
  observe: "继续观察",
};

const statusLabel: Record<RuleCandidateItem["status"], string> = {
  open: "待评审",
  accepted: "已采纳",
  rejected: "已驳回",
};

async function openInIteration(candidateId: string): Promise<void> {
  const iterationId = await gov.createIterationForCandidate(candidateId);
  if (iterationId) {
    await router.push({ name: "iterations", params: { iterationId } });
  }
}

onMounted(() => {
  void gov.loadRuleCandidates();
});
</script>

<style scoped>
.governance-tab-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.section-header-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}

.section-header-bar small {
  display: block;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.candidates-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 12px;
}

.cand-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  width: 100%;
  gap: 8px;
}

.cand-head small {
  display: block;
  color: var(--td-text-color-secondary);
}

.cand-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.cand-meta-tags {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.cand-rec {
  margin: 0;
  font-size: 13px;
}

.cand-examples blockquote {
  margin: 4px 0 0;
  padding: 6px 10px;
  border-left: 3px solid var(--td-component-border);
  background: var(--td-bg-color-secondarycontainer);
  font-size: 12px;
}

.cand-provenance small {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.cand-actions {
  display: flex;
  gap: 8px;
}

.load-more-center {
  display: flex;
  justify-content: center;
}
</style>

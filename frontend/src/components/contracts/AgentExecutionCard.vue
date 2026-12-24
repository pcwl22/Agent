<template>
  <t-card :bordered="true" class="agent-exec-card" aria-label="Agent 执行状态">
    <template #header>
      <div class="agent-exec-head">
        <div>
          <strong>Agent 编排执行状态</strong>
          <small>{{ task ? taskStatusLabel[task.status] : "正在查询任务状态..." }}</small>
        </div>
        <t-button variant="outline" size="small" @click="$emit('refresh')">
          <template #icon><RefreshIcon /></template>
          刷新进度
        </t-button>
      </div>
    </template>

    <div class="agent-steps-grid">
      <div
        v-for="agent in agents"
        :key="agent.name"
        class="agent-step-box"
        :class="`status-${agent.status}`"
      >
        <div class="agent-step-top">
          <strong>{{ agentNames[agent.name] ?? agent.name }}</strong>
          <t-tag size="small" :theme="stepTheme[agent.status]" variant="light">
            {{ stepLabels[agent.status] }}
          </t-tag>
        </div>
        <small class="agent-duration">
          {{ agent.duration_ms != null ? `耗时 ${(agent.duration_ms / 1000).toFixed(2)} 秒` : "等待中" }}
        </small>
      </div>
    </div>

    <t-alert
      v-if="task?.status === 'failed' || task?.status === 'dead_letter'"
      theme="error"
      message="任务未能完成，请检查失败节点后重试。"
      class="agent-alert"
    />

    <div v-if="task?.status === 'dead_letter' || (task?.status === 'succeeded' && task.report_id)" class="agent-footer-actions">
      <t-button
        v-if="task?.status === 'dead_letter'"
        theme="warning"
        variant="outline"
        :disabled="busy"
        @click="$emit('retry')"
      >
        重新入队
      </t-button>
      <t-button
        v-if="task?.status === 'succeeded' && task.report_id"
        theme="primary"
        @click="$emit('openReport', task.report_id)"
      >
        打开审查报告
      </t-button>
    </div>
  </t-card>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { RefreshIcon } from "tdesign-icons-vue-next";
import type { AgentTask, JobStatus } from "@/types";

const props = defineProps<{
  task: AgentTask | null;
  busy: boolean;
}>();

defineEmits<{
  refresh: [];
  retry: [];
  openReport: [reportId: string];
}>();

const agentNames: Record<string, string> = {
  document_agent: "文档解析",
  clause_agent: "条款分析",
  risk_agent: "风险审查",
  report_agent: "报告生成",
};

const stepLabels: Record<string, string> = {
  waiting: "等待",
  running: "执行中",
  completed: "已完成",
  failed: "失败",
};

const stepTheme: Record<string, "default" | "primary" | "success" | "danger"> = {
  waiting: "default",
  running: "primary",
  completed: "success",
  failed: "danger",
};

const taskStatusLabel: Record<JobStatus, string> = {
  queued: "已排队，等待执行",
  running: "审查正在进行",
  succeeded: "审查任务已完成",
  failed: "审查任务失败",
  dead_letter: "任务重试次数已用尽",
};

const agents = computed(
  () =>
    props.task?.agents ??
    Object.keys(agentNames).map((name) => ({
      name,
      status: "waiting" as const,
      duration_ms: null,
    })),
);
</script>

<style scoped>
.agent-exec-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
  gap: 12px;
}

.agent-exec-head small {
  display: block;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.agent-steps-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.agent-step-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
  background: var(--td-bg-color-secondarycontainer);
}

.agent-step-box.status-running {
  border-color: var(--td-brand-color);
  background: var(--td-brand-color-light);
}

.agent-step-box.status-completed {
  border-color: var(--td-success-color-focus);
}

.agent-step-box.status-failed {
  border-color: var(--risk-high-border);
  background: var(--risk-high-bg);
}

.agent-step-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.agent-duration {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.agent-alert,
.agent-footer-actions {
  margin-top: 12px;
}

.agent-footer-actions {
  display: flex;
  gap: 8px;
}

@media (max-width: 900px) {
  .agent-steps-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 520px) {
  .agent-steps-grid {
    grid-template-columns: 1fr;
  }
}
</style>

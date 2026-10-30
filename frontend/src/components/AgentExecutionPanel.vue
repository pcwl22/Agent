<template>
  <section class="agent-execution-panel" aria-label="Agent 执行状态" aria-live="polite">
    <div class="section-heading">
      <div><h3>Agent 执行</h3><p>{{ task ? taskLabel[task.status] : "正在获取任务状态…" }}</p></div>
      <button class="ghost-button" type="button" @click="$emit('refresh')">刷新进度</button>
    </div>
    <ol class="agent-step-list">
      <li v-for="agent in agents" :key="agent.name" :class="['agent-step', agent.status]">
        <span class="agent-step-mark" aria-hidden="true">{{ marks[agent.status] }}</span>
        <div><strong>{{ names[agent.name] ?? agent.name }}</strong><span>{{ statuses[agent.status] }}</span></div>
        <small v-if="agent.duration_ms != null">{{ (agent.duration_ms / 1000).toFixed(2) }} 秒</small>
      </li>
    </ol>
    <p v-if="task?.status === 'failed' || task?.status === 'dead_letter'" class="notice error" role="alert">任务未能完成，请检查失败步骤后重试。</p>
    <button v-if="task?.status === 'dead_letter'" class="ghost-button" type="button" :disabled="busy" @click="$emit('retry')">重新入队</button>
    <button v-if="task?.status === 'succeeded' && task.report_id" class="primary-button" type="button" @click="$emit('openReport', task.report_id)">打开审查报告</button>
  </section>
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { AgentTask } from "../types";
const props = defineProps<{ task: AgentTask | null; busy: boolean }>();
defineEmits<{ refresh: []; retry: []; openReport: [reportId: string] }>();
const names: Record<string, string> = { document_agent: "文档解析", clause_agent: "条款分析", risk_agent: "风险审查", report_agent: "报告生成" };
const statuses = { waiting: "等待", running: "执行中", completed: "已完成", failed: "失败" };
const marks = { waiting: "○", running: "◉", completed: "✓", failed: "!" };
const taskLabel = { queued: "已排队，等待执行", running: "审查正在进行", succeeded: "审查任务已完成", failed: "审查任务失败", dead_letter: "任务重试次数已用尽" };
const agents = computed(() => props.task?.agents ?? Object.keys(names).map((name) => ({ name, status: "waiting" as const, duration_ms: null })));
</script>

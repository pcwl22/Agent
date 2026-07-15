<template>
  <section class="iterations-console" aria-label="自主迭代控制台">
    <header class="iteration-toolbar">
      <div>
        <p class="eyebrow">GOVERNED ITERATION</p>
        <h3>迭代运行与质量门禁</h3>
        <p>候选只在隔离规则引擎中评估；晋级和回滚均通过后端治理事务执行。</p>
      </div>
      <div class="iteration-toolbar-actions">
        <span :class="['auto-capability', health?.iteration_auto_promote_enabled ? 'enabled' : 'disabled']">
          自动晋级：{{ health?.iteration_auto_promote_enabled ? "已启用" : "已关闭" }}（只读）
        </span>
        <button class="ghost-button" type="button" :disabled="loading" @click="refresh()">
          {{ loading ? "刷新中..." : "刷新" }}
        </button>
      </div>
    </header>

    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <p v-if="message" class="notice" role="status">{{ message }}</p>

    <div class="iteration-layout">
      <section class="iteration-list-card">
        <div class="panel-head compact">
          <div>
            <h4>运行记录</h4>
            <p>最近 {{ runs.length }} 次受治理迭代</p>
          </div>
        </div>
        <div v-if="runs.length" class="iteration-list">
          <button
            v-for="run in runs"
            :key="run.iteration_id"
            :class="['iteration-list-item', { active: selectedId === run.iteration_id }]"
            type="button"
            @click="selectRun(run.iteration_id)"
          >
            <span class="iteration-list-head">
              <strong>{{ run.candidate_id }}</strong>
              <span :class="['iteration-status', iterationStatusMeta(run.status).tone]">
                {{ iterationStatusMeta(run.status).label }}
              </span>
            </span>
            <span>{{ iterationModeLabel(run.mode) }} · revision {{ run.baseline_revision }}</span>
            <small>{{ formatDate(run.updated_at) }}</small>
          </button>
        </div>
        <div v-else class="iteration-empty">暂无迭代记录。可先从规则候选队列发起后端迭代。</div>
      </section>

      <section class="iteration-detail-card">
        <template v-if="selected">
          <header class="iteration-detail-head">
            <div>
              <p class="eyebrow">{{ selected.iteration_id }}</p>
              <h4>{{ selected.candidate_id }}</h4>
              <p>{{ iterationModeLabel(selected.mode) }} · 基线 revision {{ selected.baseline_revision }}</p>
            </div>
            <span :class="['iteration-status', iterationStatusMeta(selected.status).tone]">
              {{ iterationStatusMeta(selected.status).label }}
            </span>
          </header>

          <section class="iteration-section">
            <div class="panel-head compact">
              <div>
                <h4>质量门禁</h4>
                <p>候选指标必须满足全部企业级回归约束。</p>
              </div>
              <strong :class="['gate-summary', qualityGate?.passed ? 'passed' : 'blocked']">
                {{ qualityGate ? (qualityGate.passed ? "全部通过" : "存在阻断") : "暂无结果" }}
              </strong>
            </div>

            <div :class="['dataset-identity-panel', datasetPresentation.verified ? 'verified' : 'unverified']">
              <div class="dataset-identity-head">
                <div>
                  <strong>评估数据集身份</strong>
                  <small>{{ datasetPresentation.message }}</small>
                </div>
                <code :title="selected.result.evaluation_dataset_sha256 || datasetIdentity?.dataset_root_sha256">
                  SHA-256 {{ datasetPresentation.hashLabel }}
                </code>
              </div>
              <div v-if="datasetIdentity" class="dataset-count-grid">
                <article>
                  <span>内置纳入</span>
                  <strong>{{ datasetIdentity.counts.builtin_included }}</strong>
                </article>
                <article>
                  <span>真实样本观察</span>
                  <strong>{{ datasetIdentity.counts.real_observed }}</strong>
                </article>
                <article>
                  <span>真实样本纳入</span>
                  <strong>{{ datasetIdentity.counts.real_included }}</strong>
                </article>
                <article>
                  <span>真实样本排除</span>
                  <strong>{{ datasetIdentity.counts.real_excluded }}</strong>
                </article>
                <article>
                  <span>门禁总用例</span>
                  <strong>{{ datasetIdentity.counts.total_included }}</strong>
                </article>
              </div>
              <div v-if="datasetExclusions.length" class="dataset-exclusion-list">
                <strong>排除原因</strong>
                <div v-for="item in datasetExclusions" :key="item.code">
                  <span>{{ item.label }}</span>
                  <strong>{{ item.count }}</strong>
                </div>
              </div>
            </div>

            <div v-if="baseline && candidate" class="iteration-metrics">
              <article v-for="metric in metricRows" :key="metric.key">
                <span>{{ metric.label }}</span>
                <strong>{{ metric.candidate }}</strong>
                <small>基线 {{ metric.baseline }} · 变化 {{ metric.delta }}</small>
              </article>
            </div>
            <div v-if="qualityGate?.gates.length" class="gate-list">
              <div v-for="gate in qualityGate.gates" :key="gate.name">
                <span>{{ gateLabel(gate.name) }}</span>
                <code>观测 {{ gate.observed }} / 阈值 {{ gate.threshold }}</code>
                <strong :class="gate.passed ? 'passed' : 'blocked'">{{ gate.passed ? "通过" : "阻断" }}</strong>
              </div>
            </div>
          </section>

          <section v-if="canApproveSelected || canRollbackSelected" class="iteration-section iteration-actions-panel">
            <h4>{{ canApproveSelected ? "人工审批" : "生产回滚" }}</h4>
            <label>
              操作人
              <input v-model.trim="actor" autocomplete="off" placeholder="请输入可追溯的操作人标识" />
            </label>
            <label v-if="canRollbackSelected">
              回滚原因
              <input v-model.trim="rollbackReason" placeholder="例如：canary 指标回归" />
            </label>
            <button
              v-if="canApproveSelected"
              class="primary-button"
              type="button"
              :disabled="acting || !actor"
              @click="approve"
            >
              {{ acting ? "提交中..." : "审批并原子晋级" }}
            </button>
            <button
              v-else
              class="ghost-button danger"
              type="button"
              :disabled="acting || !actor || !rollbackReason"
              @click="rollback"
            >
              {{ acting ? "提交中..." : "确认回滚到基线" }}
            </button>
          </section>

          <section class="iteration-section">
            <div class="panel-head compact">
              <div>
                <h4>审计事件</h4>
                <p>按控制平面持久化顺序展示。</p>
              </div>
            </div>
            <ol v-if="selected.events?.length" class="iteration-events">
              <li v-for="event in selected.events" :key="event.id">
                <span></span>
                <div>
                  <strong>{{ iterationEventLabel(event.event_type) }}</strong>
                  <small>{{ formatDate(event.created_at) }}</small>
                  <code v-if="Object.keys(event.detail).length">{{ JSON.stringify(event.detail) }}</code>
                </div>
              </li>
            </ol>
            <p v-else class="muted">暂无审计事件。</p>
          </section>
        </template>
        <div v-else class="iteration-empty">选择一条运行记录查看门禁和审计详情。</div>
      </section>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onMounted, ref, watch, type ComputedRef } from "vue";

import type { ApiClient } from "../api";
import {
  datasetExclusionLabel,
  datasetIdentityPresentation,
} from "../datasetPresentation";
import {
  canApproveIteration,
  canRollbackIteration,
  formatMetricDelta,
  iterationEventLabel,
  iterationModeLabel,
  iterationStatusMeta,
} from "../iterationPresentation";
import { formatDate, formatMetric } from "../utils";
import type { AuthMeResponse, HealthResponse, IterationMetrics, IterationRun } from "../types";

const props = defineProps<{
  apiBase: string;
  apiKey: string;
  health: HealthResponse | null;
  identity: AuthMeResponse | null;
  preferredIterationId?: string | null;
}>();

const runs = ref<IterationRun[]>([]);
const selected = ref<IterationRun | null>(null);
const selectedId = ref<string | null>(null);
const loading = ref(false);
const acting = ref(false);
const error = ref("");
const message = ref("");
const actor = ref("");
const rollbackReason = ref("");
// Shared ApiClient provided by App.vue; ComputedRef keeps apiBase/apiKey reactivity.
const client = inject("apiClient") as ComputedRef<ApiClient>;
const baseline = computed(() => selected.value?.result.baseline);
const candidate = computed(() => selected.value?.result.candidate);
const qualityGate = computed(() => selected.value?.result.quality_gate);
const datasetIdentity = computed(() => selected.value?.result.dataset_identity);
const datasetPresentation = computed(() => datasetIdentityPresentation(datasetIdentity.value));
const canApproveSelected = computed(() => (
  props.identity?.capabilities.iteration_approve === true
  && !!selected.value
  && canApproveIteration(selected.value.status)
));
const canRollbackSelected = computed(() => (
  props.identity?.capabilities.iteration_rollback === true
  && !!selected.value
  && canRollbackIteration(selected.value.status)
));
const datasetExclusions = computed(() => Object.entries(datasetIdentity.value?.excluded_by_reason ?? {})
  .map(([code, count]) => ({ code, count, label: datasetExclusionLabel(code) }))
  .sort((left, right) => right.count - left.count || left.code.localeCompare(right.code)));

const metricRows = computed(() => {
  if (!baseline.value || !candidate.value) return [];
  const rows: Array<{ key: keyof IterationMetrics; label: string; percent?: boolean }> = [
    { key: "average_recall", label: "平均召回", percent: true },
    { key: "cases", label: "评估用例" },
    { key: "failed", label: "失败用例" },
    { key: "missed", label: "漏报" },
    { key: "violations", label: "违规命中" },
    { key: "unexpected", label: "意外命中" },
  ];
  return rows.map((row) => ({
    ...row,
    baseline: formatMetric(baseline.value![row.key], row.percent),
    candidate: formatMetric(candidate.value![row.key], row.percent),
    delta: formatMetricDelta(baseline.value![row.key], candidate.value![row.key], { percent: row.percent }),
  }));
});

function gateLabel(name: string): string {
  return {
    minimum_cases: "最小用例数",
    average_recall_drop: "召回下降",
    failed_increase: "失败用例增加",
    missed_increase: "漏报增加",
    violations_increase: "违规命中增加",
    unexpected_increase: "意外命中增加",
  }[name] ?? name;
}

async function refresh(preferredId = selectedId.value) {
  loading.value = true;
  error.value = "";
  try {
    runs.value = await client.value.listIterations();
    const nextId = preferredId && runs.value.some((run) => run.iteration_id === preferredId)
      ? preferredId
      : runs.value[0]?.iteration_id ?? null;
    if (nextId) await selectRun(nextId);
    else {
      selectedId.value = null;
      selected.value = null;
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : "加载迭代记录失败";
  } finally {
    loading.value = false;
  }
}

async function selectRun(iterationId: string) {
  selectedId.value = iterationId;
  error.value = "";
  try {
    selected.value = await client.value.getIteration(iterationId);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "加载迭代详情失败";
  }
}

async function approve() {
  if (!selected.value || !actor.value) return;
  acting.value = true;
  error.value = "";
  message.value = "";
  try {
    await client.value.approveIteration(selected.value.iteration_id, actor.value);
    message.value = "审批完成，候选已通过控制平面原子晋级。";
    await refresh(selected.value.iteration_id);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "审批失败";
  } finally {
    acting.value = false;
  }
}

async function rollback() {
  if (!selected.value || !actor.value || !rollbackReason.value) return;
  acting.value = true;
  error.value = "";
  message.value = "";
  try {
    await client.value.rollbackIteration(selected.value.iteration_id, actor.value, rollbackReason.value);
    message.value = "回滚完成，运行时规则已恢复到该迭代基线。";
    await refresh(selected.value.iteration_id);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "回滚失败";
  } finally {
    acting.value = false;
  }
}

watch(
  () => props.preferredIterationId,
  (iterationId) => {
    if (iterationId && iterationId !== selectedId.value) void refresh(iterationId);
  },
);

onMounted(() => refresh(props.preferredIterationId ?? null));
</script>

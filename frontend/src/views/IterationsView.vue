<template>
  <section class="page-container iterations-view" aria-label="自主迭代控制台">
    <t-card :bordered="true" size="small">
      <div class="iter-toolbar">
        <div>
          <t-tag theme="primary" variant="light" size="small">GOVERNED ITERATION</t-tag>
          <h2 class="iter-title">迭代运行与质量门禁</h2>
          <p class="iter-sub">候选只在隔离规则引擎中评估；晋级和回滚均通过后端治理事务执行。</p>
        </div>
        <div class="iter-toolbar-right">
          <t-tag :theme="auth.health?.iteration_auto_promote_enabled ? 'success' : 'default'" variant="light">
            自动晋级：{{ auth.health?.iteration_auto_promote_enabled ? "已启用" : "已关闭" }}（只读）
          </t-tag>
          <t-button variant="outline" :loading="iterations.loading" @click="iterations.refresh()">
            <template #icon><RefreshIcon /></template>
            刷新
          </t-button>
        </div>
      </div>
    </t-card>

    <t-alert v-if="iterations.error" theme="error" :message="iterations.error" close @close="iterations.error = ''" />
    <t-alert v-if="iterations.message" theme="success" :message="iterations.message" close @close="iterations.message = ''" />

    <div class="iter-master-detail">
      <t-card title="运行记录" :subtitle="`最近 ${iterations.runs.length} 次受治理迭代`" :bordered="true" class="iter-list-card">
        <div v-if="iterations.runs.length" class="iter-run-list">
          <button
            v-for="run in iterations.runs"
            :key="run.iteration_id"
            type="button"
            class="iter-run-item"
            :class="{ active: iterations.selectedId === run.iteration_id }"
            @click="iterations.selectRun(run.iteration_id)"
          >
            <div class="run-item-top">
              <strong>{{ run.candidate_id }}</strong>
              <t-tag size="small" :theme="iterationStatusMeta(run.status).theme" variant="light">
                {{ iterationStatusMeta(run.status).label }}
              </t-tag>
            </div>
            <span class="run-item-meta">{{ iterationModeLabel(run.mode) }} · revision {{ run.baseline_revision }}</span>
            <small class="run-item-date">{{ formatDate(run.updated_at) }}</small>
          </button>
        </div>
        <t-empty v-else description="暂无迭代记录，可先从规则治理中心候选队列发起评估。" />
      </t-card>

      <t-card :bordered="true" class="iter-detail-card">
        <template v-if="iterations.selected">
          <div class="detail-head">
            <div>
              <span class="mono-code">{{ iterations.selected.iteration_id }}</span>
              <h3>{{ iterations.selected.candidate_id }}</h3>
              <p class="detail-sub">
                {{ iterationModeLabel(iterations.selected.mode) }} · 基线 revision {{ iterations.selected.baseline_revision }}
              </p>
            </div>
            <div class="detail-head-actions">
              <t-tag :theme="iterationStatusMeta(iterations.selected.status).theme" variant="light">
                {{ iterationStatusMeta(iterations.selected.status).label }}
              </t-tag>
              <t-popconfirm
                v-if="iterations.canDeleteSelected"
                content="确认删除这条迭代运行记录？关联审批和事件会移除，全局审计日志保留。"
                theme="danger"
                @confirm="iterations.deleteSelected()"
              >
                <t-button size="small" theme="danger" variant="text" :loading="iterations.acting">
                  删除运行记录
                </t-button>
              </t-popconfirm>
            </div>
          </div>

          <t-divider />

          <div class="section-block">
            <div class="section-head-row">
              <div>
                <h4>质量门禁与数据集身份</h4>
                <small>候选指标必须满足全部企业级回归约束。</small>
              </div>
              <t-tag
                :theme="iterations.qualityGate ? (iterations.qualityGate.passed ? 'success' : 'danger') : 'default'"
                variant="light"
              >
                {{ iterations.qualityGate ? (iterations.qualityGate.passed ? "全部通过" : "存在阻断") : "暂无结果" }}
              </t-tag>
            </div>

            <div
              class="dataset-identity-box"
              :class="iterations.datasetPresentation.verified ? 'verified' : 'unverified'"
            >
              <div class="dataset-top">
                <div>
                  <strong>评估数据集身份</strong>
                  <p>{{ iterations.datasetPresentation.message }}</p>
                </div>
                <t-tag variant="outline" class="mono-code">
                  SHA-256 {{ iterations.datasetPresentation.hashLabel }}
                </t-tag>
              </div>

              <div v-if="iterations.datasetIdentity" class="dataset-counts-grid">
                <div class="count-cell"><span>内置纳入</span><strong>{{ iterations.datasetIdentity.counts.builtin_included }}</strong></div>
                <div class="count-cell"><span>真实观察</span><strong>{{ iterations.datasetIdentity.counts.real_observed }}</strong></div>
                <div class="count-cell"><span>真实纳入</span><strong>{{ iterations.datasetIdentity.counts.real_included }}</strong></div>
                <div class="count-cell"><span>真实排除</span><strong>{{ iterations.datasetIdentity.counts.real_excluded }}</strong></div>
                <div class="count-cell"><span>门禁总用例</span><strong>{{ iterations.datasetIdentity.counts.total_included }}</strong></div>
              </div>

              <div v-if="iterations.datasetExclusions.length" class="exclusions-row">
                <t-tag v-for="ex in iterations.datasetExclusions" :key="ex.code" size="small" variant="light">
                  {{ ex.label }}：{{ ex.count }}
                </t-tag>
              </div>
            </div>

            <t-alert
              v-if="iterations.resultPresentation.errorMessage"
              theme="error"
              :message="iterations.resultPresentation.errorMessage"
            />
            <t-alert
              v-else-if="!iterations.resultPresentation.complete"
              theme="info"
              message="当前记录尚未生成完整评估结果，可稍后刷新查看状态和审计事件。"
            />

            <t-table
              v-if="iterations.metricRows.length"
              :data="iterations.metricRows"
              :columns="metricColumns"
              row-key="key"
              size="small"
              bordered
            />

            <div v-if="iterations.qualityGate?.gates?.length" class="gates-grid">
              <div v-for="gate in iterations.qualityGate.gates" :key="gate.name" class="gate-item">
                <span>{{ gateLabel(gate.name) }}</span>
                <small class="mono-code">观测 {{ gate.observed }} / 阈值 {{ gate.threshold }}</small>
                <t-tag size="small" :theme="gate.passed ? 'success' : 'danger'" variant="light">
                  {{ gate.passed ? "通过" : "阻断" }}
                </t-tag>
              </div>
            </div>
          </div>

          <div
            v-if="iterations.canApproveSelected || iterations.canRollbackSelected"
            class="section-block governance-action-box"
          >
            <h4>{{ iterations.canApproveSelected ? "人工审批与原子晋级" : "生产回滚处置" }}</h4>
            <t-form layout="inline">
              <t-form-item label="操作人">
                <t-input v-model.trim="actor" placeholder="可追溯操作人标识" />
              </t-form-item>
              <t-form-item v-if="iterations.canRollbackSelected" label="回滚原因">
                <t-input v-model.trim="rollbackReason" placeholder="例如：canary 指标回归" />
              </t-form-item>
              <t-form-item>
                <t-button
                  v-if="iterations.canApproveSelected"
                  theme="primary"
                  :loading="iterations.acting"
                  :disabled="!actor"
                  @click="iterations.approve(actor)"
                >
                  审批并原子晋级
                </t-button>
                <t-button
                  v-else
                  theme="danger"
                  variant="outline"
                  :loading="iterations.acting"
                  :disabled="!actor || !rollbackReason"
                  @click="iterations.rollback(actor, rollbackReason)"
                >
                  确认回滚到基线
                </t-button>
              </t-form-item>
            </t-form>
          </div>

          <div class="section-block">
            <h4>审计事件轨迹</h4>
            <t-timeline v-if="iterations.selected.events?.length" mode="same">
              <t-timeline-item
                v-for="ev in iterations.selected.events"
                :key="ev.id"
                :label="formatDate(ev.created_at)"
              >
                <strong>{{ iterationEventLabel(ev.event_type) }}</strong>
                <pre v-if="Object.keys(ev.detail ?? {}).length" class="event-detail-json">{{ JSON.stringify(ev.detail, null, 2) }}</pre>
              </t-timeline-item>
            </t-timeline>
            <t-empty v-else description="暂无审计事件" />
          </div>
        </template>
        <t-empty
          v-else
          :description="
            iterations.runs.length
              ? '请选择一条运行记录查看门禁与审计详情'
              : '暂无可查看的运行记录，请先在规则治理中心发起候选评估'
          "
        />
      </t-card>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { RefreshIcon } from "tdesign-icons-vue-next";
import { useAuthStore } from "@/stores/auth";
import { useIterationsStore } from "@/stores/iterations";
import { formatDate } from "@/utils/format";
import {
  gateLabel,
  iterationEventLabel,
  iterationModeLabel,
  iterationStatusMeta,
} from "@/utils/iterationPresentation";

const route = useRoute();
const auth = useAuthStore();
const iterations = useIterationsStore();

const actor = ref(auth.identity?.actor_id ?? "");
const rollbackReason = ref("");

const metricColumns = [
  { colKey: "label", title: "指标" },
  { colKey: "baseline", title: "基线" },
  { colKey: "candidate", title: "候选" },
  { colKey: "delta", title: "变化" },
];

watch(
  () => route.params.iterationId,
  (val) => {
    const id = typeof val === "string" ? val : null;
    if (id && id !== iterations.selectedId) {
      void iterations.refresh(id);
    }
  },
);

onMounted(() => {
  const initialId = typeof route.params.iterationId === "string" ? route.params.iterationId : null;
  void iterations.refresh(initialId);
});
</script>

<style scoped>
.iter-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.iter-title {
  margin: 6px 0 2px;
  font-size: 18px;
}

.iter-sub {
  margin: 0;
  font-size: 13px;
  color: var(--td-text-color-secondary);
}

.iter-toolbar-right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.iter-master-detail {
  display: grid;
  grid-template-columns: minmax(260px, 320px) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.iter-run-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 620px;
  overflow-y: auto;
}

.iter-run-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
  background: var(--td-bg-color-container);
  color: var(--td-text-color-primary);
  text-align: left;
  cursor: pointer;
}

.iter-run-item.active {
  border-color: var(--td-brand-color);
  background: var(--td-brand-color-light);
}

.run-item-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.run-item-meta,
.run-item-date {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.detail-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.detail-head h3 {
  margin: 4px 0;
}

.detail-sub {
  margin: 0;
  font-size: 13px;
  color: var(--td-text-color-secondary);
}

.detail-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.section-block {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-top: 16px;
}

.section-head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.section-head-row h4 {
  margin: 0;
}

.section-head-row small {
  color: var(--td-text-color-secondary);
}

.dataset-identity-box {
  padding: 12px 14px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
  background: var(--td-bg-color-secondarycontainer);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dataset-identity-box.verified {
  border-left: 3px solid #16a34a;
}

.dataset-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 8px;
}

.dataset-top p {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.dataset-counts-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
}

.count-cell {
  padding: 8px;
  border-radius: 4px;
  background: var(--td-bg-color-container);
  border: 1px solid var(--td-component-stroke);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.count-cell span {
  font-size: 11px;
  color: var(--td-text-color-secondary);
}

.exclusions-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.gates-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 8px;
}

.gate-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 4px;
  border: 1px solid var(--td-component-stroke);
}

.governance-action-box {
  padding: 14px;
  border-radius: var(--td-radius-default);
  background: var(--td-bg-color-secondarycontainer);
  border: 1px solid var(--td-component-stroke);
}

.governance-action-box h4 {
  margin: 0;
}

.event-detail-json {
  margin: 4px 0 0;
  padding: 6px 8px;
  border-radius: 4px;
  background: var(--td-bg-color-secondarycontainer);
  font-size: 11px;
  overflow-x: auto;
}

@media (max-width: 960px) {
  .iter-master-detail {
    grid-template-columns: 1fr;
  }

  .dataset-counts-grid {
    grid-template-columns: repeat(2, 1fr);
  }
}
</style>

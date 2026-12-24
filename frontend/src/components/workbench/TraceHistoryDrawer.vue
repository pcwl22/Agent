<template>
  <t-drawer
    :visible="visible"
    size="620px"
    header="执行链路 Trace 与修订记录"
    :footer="false"
    @close="$emit('close')"
  >
    <t-tabs v-model="activeTab">
      <t-tab-panel value="trace" :label="`Agent 执行链路 (${report.trace.length})`">
        <div class="drawer-tab-body">
          <t-timeline v-if="report.trace.length" mode="same">
            <t-timeline-item
              v-for="(item, idx) in report.trace"
              :key="idx"
              :dot-color="item.status === 'failed' ? 'error' : item.status === 'degraded' ? 'warning' : 'primary'"
              :label="formatDate(item.timestamp)"
            >
              <div class="trace-item-card">
                <div class="trace-item-head">
                  <strong>{{ item.step }}</strong>
                  <div class="trace-tags">
                    <t-tag
                      size="small"
                      variant="light"
                      :theme="item.status === 'failed' ? 'danger' : item.status === 'degraded' ? 'warning' : 'success'"
                    >
                      {{ item.status }}
                    </t-tag>
                    <t-tag v-if="item.duration_ms != null" size="small" variant="outline">
                      {{ item.duration_ms }} ms
                    </t-tag>
                  </div>
                </div>
                <p class="trace-detail">{{ item.detail }}</p>
                <small v-if="item.error_code" class="trace-error-code">错误码：{{ item.error_code }}</small>
              </div>
            </t-timeline-item>
          </t-timeline>
          <t-empty v-else description="暂无执行轨迹记录" />
        </div>
      </t-tab-panel>

      <t-tab-panel value="history" :label="`条款修订记录 (${report.modification_history.length})`">
        <div class="drawer-tab-body">
          <div v-if="report.modification_history.length" class="history-list">
            <t-card
              v-for="item in report.modification_history"
              :key="`${item.clause_id}-${item.revision}`"
              size="small"
              :bordered="true"
            >
              <template #header>
                <div class="history-head">
                  <strong>rev.{{ item.revision }} · {{ item.clause_id }}</strong>
                  <small>{{ formatDate(item.updated_at) }}</small>
                </div>
              </template>
              <div class="history-diff">
                <template v-for="(seg, idx) in computeTextDiff(item.old_text, item.new_text)" :key="idx">
                  <ins v-if="seg.type === 'added'" class="diff-added">{{ seg.text }}</ins>
                  <del v-else-if="seg.type === 'removed'" class="diff-removed">{{ seg.text }}</del>
                  <span v-else>{{ seg.text }}</span>
                </template>
              </div>
            </t-card>
          </div>
          <t-empty v-else description="尚未进行条款人工修订" />
        </div>
      </t-tab-panel>
    </t-tabs>
  </t-drawer>
</template>

<script setup lang="ts">
import { ref } from "vue";
import type { ReviewReport } from "@/types";
import { formatDate } from "@/utils/format";
import { computeTextDiff } from "@/utils/textDiff";

defineProps<{
  visible: boolean;
  report: ReviewReport;
}>();

defineEmits<{
  close: [];
}>();

const activeTab = ref("trace");
</script>

<style scoped>
.drawer-tab-body {
  padding-top: 16px;
}

.trace-item-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.trace-item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.trace-tags {
  display: flex;
  gap: 6px;
}

.trace-detail {
  margin: 0;
  font-size: 13px;
  color: var(--td-text-color-secondary);
}

.trace-error-code {
  color: var(--risk-high-color);
  font-family: var(--app-font-mono);
}

.history-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.history-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
}

.history-head small {
  color: var(--td-text-color-secondary);
}

.history-diff {
  font-size: 13px;
  line-height: 1.7;
  white-space: pre-wrap;
}
</style>

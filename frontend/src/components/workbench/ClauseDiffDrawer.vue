<template>
  <t-drawer
    :visible="visible"
    size="680px"
    :header="finding ? `修订条款与 Diff 对比 · ${finding.title}` : '修订条款'"
    @close="$emit('close')"
  >
    <div v-if="finding" class="diff-drawer-body">
      <t-card v-if="rewriteSuggestion" size="small" :bordered="true" class="ai-rewrite-card">
        <div class="ai-rewrite-head">
          <div>
            <strong>AI 整改建议文本</strong>
            <p class="ai-rewrite-text">{{ rewriteSuggestion }}</p>
          </div>
          <t-button
            v-if="draftText !== rewriteSuggestion"
            theme="primary"
            variant="outline"
            size="small"
            class="fill-rewrite-btn"
            @click="applyRewriteSuggestion"
          >
            一键填入整改建议
          </t-button>
        </div>
      </t-card>

      <div class="diff-preview-section">
        <div class="diff-section-header">
          <strong>实时修订对比 (Diff)</strong>
          <div class="diff-badges">
            <t-tag v-if="stats.changed" size="small" theme="success" variant="light">
              +{{ stats.addedChars }} 字
            </t-tag>
            <t-tag v-if="stats.changed" size="small" theme="danger" variant="light">
              -{{ stats.removedChars }} 字
            </t-tag>
            <t-tag v-if="!stats.changed" size="small" variant="light">尚未修改</t-tag>
          </div>
        </div>
        <div class="diff-rendered-box" aria-label="文本差异预览">
          <template v-for="(seg, idx) in diffSegments" :key="idx">
            <ins v-if="seg.type === 'added'" class="diff-added">{{ seg.text }}</ins>
            <del v-else-if="seg.type === 'removed'" class="diff-removed">{{ seg.text }}</del>
            <span v-else>{{ seg.text }}</span>
          </template>
          <span v-if="!diffSegments.length" class="empty-diff-hint">暂无对照文本</span>
        </div>
      </div>

      <div class="editor-section">
        <div class="diff-section-header">
          <strong>编辑条款正文</strong>
          <t-button
            v-if="draftText !== originalText"
            variant="text"
            size="small"
            @click="draftText = originalText"
          >
            重置为原文
          </t-button>
        </div>
        <t-textarea
          v-model="draftText"
          :autosize="{ minRows: 8, maxRows: 16 }"
          placeholder="在此编辑合同条款正文..."
        />
      </div>
    </div>

    <template #footer>
      <div class="drawer-footer-actions">
        <t-button variant="outline" @click="$emit('close')">取消</t-button>
        <t-button
          theme="primary"
          :loading="saving"
          :disabled="!draftText.trim()"
          @click="saveChanges"
        >
          保存修改
        </t-button>
      </div>
    </template>
  </t-drawer>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { MessagePlugin } from "tdesign-vue-next";
import type { Finding, ReviewReport } from "@/types";
import { rewriteSuggestionOf } from "@/utils/findings";
import { computeTextDiff, diffStats } from "@/utils/textDiff";

const props = defineProps<{
  visible: boolean;
  report: ReviewReport;
  finding: Finding | null;
}>();

const emit = defineEmits<{
  close: [];
  save: [findingId: string, clauseId: string, text: string, done: (ok: boolean) => void];
}>();

const draftText = ref("");
const saving = ref(false);

const originalClause = computed(() => {
  if (!props.finding?.clause_id) return null;
  return props.report.clauses.find((c) => c.id === props.finding!.clause_id) ?? null;
});

const originalText = computed(
  () =>
    originalClause.value?.text ??
    props.finding?.evidence.quote ??
    props.finding?.suggestion ??
    "",
);

const rewriteSuggestion = computed(() => (props.finding ? rewriteSuggestionOf(props.finding) : ""));

const diffSegments = computed(() => computeTextDiff(originalText.value, draftText.value));
const stats = computed(() => diffStats(diffSegments.value));

watch(
  () => [props.visible, props.finding?.id],
  () => {
    if (props.visible && props.finding) {
      draftText.value = originalClause.value?.text || rewriteSuggestion.value || props.finding.suggestion || "";
    }
  },
  { immediate: true },
);

function applyRewriteSuggestion(): void {
  if (!rewriteSuggestion.value) return;
  draftText.value = rewriteSuggestion.value;
  MessagePlugin.info("已填入 AI 整改建议文本，可对照上方 Diff 检查后保存");
}

function saveChanges(): void {
  if (!props.finding || !draftText.value.trim()) return;
  saving.value = true;
  emit(
    "save",
    props.finding.id,
    props.finding.clause_id ?? "__append__",
    draftText.value,
    (ok) => {
      saving.value = false;
      if (ok) {
        MessagePlugin.success("条款修订已保存并更新报告版本");
        emit("close");
      }
    },
  );
}
</script>

<style scoped>
.diff-drawer-body {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.ai-rewrite-card {
  background: var(--td-bg-color-secondarycontainer);
}

.ai-rewrite-head {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ai-rewrite-text {
  margin: 6px 0 0;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  color: var(--td-text-color-secondary);
}

.fill-rewrite-btn {
  align-self: flex-start;
}

.diff-preview-section,
.editor-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.diff-section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.diff-badges {
  display: flex;
  gap: 6px;
}

.diff-rendered-box {
  padding: 12px 14px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
  background: var(--app-paper-bg);
  font-size: 14px;
  line-height: 1.75;
  white-space: pre-wrap;
  max-height: 220px;
  overflow-y: auto;
}

.empty-diff-hint {
  color: var(--td-text-color-placeholder);
}

.drawer-footer-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>

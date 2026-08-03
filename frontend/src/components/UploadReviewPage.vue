<!--
  Contract review upload page.
  Presents the right-side workbench entry point for selecting a contract and starting review jobs.
-->
<template>
  <section class="content-panel upload-page">
    <div>
      <p class="eyebrow"><Sparkles :size="14" aria-hidden="true" /> READY / REVIEW</p>
      <h2>选择一份合同开始审查</h2>
      <p>结果将按当前后端存储配置保存，可审查状态、追踪证据，并导出 PDF 报告。</p>
    </div>

    <div class="action-grid">
      <label class="file-drop large">
        <input type="file" accept=".pdf,.docx,.txt" @click="resetInput" @change="onFile" />
        <UploadCloud class="file-drop-icon" :size="30" :stroke-width="1.5" aria-hidden="true" />
        <strong>{{ selectedFileName }}</strong>
        <span>支持 PDF、DOCX、TXT</span>
      </label>

      <section class="review-perspective-panel" aria-label="审查视角">
        <div>
          <strong>审查视角</strong>
          <small>{{ perspectiveNote }}</small>
        </div>
        <div class="segmented-control compact" role="radiogroup" aria-label="审查身份选择">
          <button
            v-for="option in perspectiveOptions"
            :key="option.value"
            type="button"
            role="radio"
            :class="{ active: reviewPerspective === option.value }"
            :aria-checked="reviewPerspective === option.value"
            @click="$emit('update:reviewPerspective', option.value)"
          >
            {{ option.label }}
          </button>
        </div>
      </section>

      <div class="review-start-actions">
        <button class="primary-button button-with-icon" type="button" :disabled="!canReview || busy" @click="$emit('runReview')">
          <Play :size="16" aria-hidden="true" />
          <span>同步审查</span>
        </button>
        <button class="ghost-button button-with-icon" type="button" :disabled="!canReview || busy" @click="$emit('submitJob')">
          <Clock3 :size="16" aria-hidden="true" />
          <span>后台任务</span>
        </button>
      </div>

      <div v-if="job" class="job-card">
        <div>
          <strong>{{ job.job_id }}</strong>
          <span :class="['status-pill', job.status]">{{ job.status }}</span>
        </div>
        <small v-if="job.error">{{ job.error }}</small>
        <small v-else-if="job.status === 'queued' || job.status === 'running'">任务状态会自动刷新，可继续停留在本页等待。</small>
        <div class="inline-actions">
          <button class="text-button" @click="$emit('refreshJob')">立即刷新</button>
          <button v-if="job.status === 'dead_letter'" class="text-button" @click="$emit('retryJob')">重新入队</button>
          <button v-if="job.report_id" class="text-button" @click="$emit('openReport', job.report_id)">打开报告</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { Clock3, Play, Sparkles, UploadCloud } from "@lucide/vue";
import type { ReviewJob, ReviewPerspective } from "../types";

const props = defineProps<{
  selectedFileName: string;
  canReview: boolean;
  busy: boolean;
  job: ReviewJob | null;
  reviewPerspective: ReviewPerspective;
}>();

const emit = defineEmits<{
  fileSelected: [file: File | null];
  "update:reviewPerspective": [value: ReviewPerspective];
  runReview: [];
  submitJob: [];
  refreshJob: [];
  retryJob: [];
  openReport: [reportId: string];
}>();

const perspectiveOptions: Array<{ label: string; value: ReviewPerspective; note: string }> = [
  { label: "中立", value: "neutral", note: "客观识别条款本身风险" },
  { label: "甲方", value: "party_a", note: "把甲方视为我方" },
  { label: "乙方", value: "party_b", note: "把乙方视为我方" },
];

const perspectiveNote = computed(
  () => perspectiveOptions.find((option) => option.value === props.reviewPerspective)?.note ?? "",
);

function onFile(event: Event) {
  const input = event.target as HTMLInputElement;
  emit("fileSelected", input.files?.[0] ?? null);
}

function resetInput(event: Event) {
  (event.target as HTMLInputElement).value = "";
}
</script>

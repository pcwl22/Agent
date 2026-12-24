<template>
  <section class="upload-workspace">
    <t-card :bordered="true" class="upload-main-card">
      <template #header>
        <div class="upload-card-head">
          <div>
            <t-tag theme="primary" variant="light" size="small">READY / REVIEW</t-tag>
            <h2>选择或上传一份合同开始审查</h2>
            <p>支持 PDF、DOCX、TXT 格式；审查结果将持久化保存，支持条款证据溯源、在线修订对比与多格式导出。</p>
          </div>
        </div>
      </template>

      <div class="upload-stack">
        <div
          class="file-drop-zone"
          :class="{ 'has-file': Boolean(review.selectedFile), 'drag-over': dragging }"
          @dragover.prevent="dragging = true"
          @dragleave.prevent="dragging = false"
          @drop.prevent="onDrop"
          @click="triggerFilePicker"
        >
          <input
            :key="review.uploadSessionKey"
            ref="fileInputRef"
            type="file"
            accept=".pdf,.docx,.txt"
            class="hidden-file-input"
            aria-label="选择合同文件"
            @change="onFileChange"
          />
          <UploadIcon size="34" class="drop-icon" />
          <strong class="drop-title">
            {{ review.selectedFile ? review.selectedFile.name : "点击或拖拽合同文件到此处" }}
          </strong>
          <span class="drop-hint">支持 PDF、DOCX、TXT；建议使用结构清晰的正文或示例文本</span>
        </div>

        <section class="presets-box" aria-label="演示合同样本">
          <div class="presets-head">
            <span class="presets-title">快速演示样本</span>
            <small class="presets-subtitle">点击一键载入预置合同并自动匹配推荐视角</small>
          </div>
          <div class="presets-chips">
            <t-button
              v-for="preset in DEMO_CONTRACT_PRESETS"
              :key="preset.id"
              :theme="review.selectedFileName === preset.filename ? 'primary' : 'default'"
              :variant="review.selectedFileName === preset.filename ? 'base' : 'outline'"
              size="small"
              class="demo-preset-chip"
              :title="preset.description"
              @click="loadPreset(preset)"
            >
              <span>{{ preset.name }}</span>
              <t-tag size="small" variant="light" :theme="preset.id === 'payment-penalty' ? 'danger' : 'default'">
                {{ preset.tag }}
              </t-tag>
            </t-button>
          </div>
        </section>

        <section class="perspective-box" aria-label="审查视角">
          <div class="perspective-info">
            <strong>审查视角</strong>
            <small>{{ currentPerspectiveNote }}</small>
          </div>
          <t-radio-group
            :value="settings.reviewPerspective"
            variant="default-filled"
            @change="onPerspectiveChange"
          >
            <t-radio-button
              v-for="opt in perspectiveOptions"
              :key="opt.value"
              :value="opt.value"
            >
              {{ opt.label }}
            </t-radio-button>
          </t-radio-group>
        </section>

        <div class="upload-actions">
          <t-button
            theme="primary"
            size="large"
            :disabled="!review.selectedFile || review.busy"
            :loading="review.busy && !review.job"
            @click="onRunSync"
          >
            <template #icon><PlayCircleIcon /></template>
            同步审查
          </t-button>
          <t-button
            variant="outline"
            size="large"
            :disabled="!review.selectedFile || review.busy"
            @click="onSubmitJob"
          >
            <template #icon><TimeIcon /></template>
            提交后台任务
          </t-button>
        </div>

        <t-card v-if="review.progress.active" :bordered="true" size="small" class="progress-card">
          <div class="progress-head">
            <strong>{{ review.progress.title }}</strong>
            <span>{{ review.progress.percent }}%</span>
          </div>
          <t-progress :percentage="review.progress.percent" :label="false" status="active" />
          <t-steps :current="currentStepIndex" readonly class="progress-steps-bar">
            <t-step-item
              v-for="step in review.progress.steps"
              :key="step.key"
              :title="step.label"
            />
          </t-steps>
        </t-card>

        <t-card v-if="review.job" :bordered="true" size="small" class="job-status-card">
          <div class="job-card-row">
            <div>
              <strong class="mono-code">{{ review.job.job_id }}</strong>
              <p class="job-meta">{{ review.job.filename }}</p>
            </div>
            <t-tag :theme="jobTagTheme(review.job.status)" variant="light">
              {{ review.job.status }}
            </t-tag>
          </div>
          <t-alert v-if="review.job.error" theme="error" :message="review.job.error" />
          <p v-else-if="['queued', 'running'].includes(review.job.status)" class="job-wait-hint">
            后台审查队列正在处理，状态会自动刷新。
          </p>
          <div class="job-card-actions">
            <t-button size="small" variant="text" @click="review.refreshJob(false)">立即刷新</t-button>
            <t-button
              v-if="review.job.status === 'dead_letter'"
              size="small"
              theme="warning"
              variant="outline"
              @click="review.retryJob()"
            >
              重新入队
            </t-button>
            <t-button
              v-if="review.job.report_id"
              size="small"
              theme="primary"
              @click="openJobReport(review.job.report_id)"
            >
              打开报告
            </t-button>
          </div>
        </t-card>
      </div>
    </t-card>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { useRouter } from "vue-router";
import { MessagePlugin } from "tdesign-vue-next";
import { PlayCircleIcon, TimeIcon, UploadIcon } from "tdesign-icons-vue-next";
import { useReviewStore } from "@/stores/review";
import { useSettingsStore } from "@/stores/settings";
import type { JobStatus, ReviewPerspective } from "@/types";
import {
  createPresetContractFile,
  DEMO_CONTRACT_PRESETS,
  type DemoContractPreset,
} from "@/utils/demoContracts";
import { perspectiveOptions } from "@/utils/labels";

const router = useRouter();
const review = useReviewStore();
const settings = useSettingsStore();

const fileInputRef = ref<HTMLInputElement | null>(null);
const dragging = ref(false);

const currentPerspectiveNote = computed(
  () => perspectiveOptions.find((o) => o.value === settings.reviewPerspective)?.note ?? "",
);

const currentStepIndex = computed(() =>
  Math.max(
    0,
    review.progress.steps.findIndex((s) => s.key === review.progress.current),
  ),
);

function jobTagTheme(status: JobStatus): "default" | "primary" | "success" | "warning" | "danger" {
  return {
    queued: "warning" as const,
    running: "primary" as const,
    succeeded: "success" as const,
    failed: "danger" as const,
    dead_letter: "danger" as const,
  }[status];
}

function triggerFilePicker(): void {
  fileInputRef.value?.click();
}

function onFileChange(event: Event): void {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0] ?? null;
  review.selectFile(file);
  input.value = "";
}

function onDrop(event: DragEvent): void {
  dragging.value = false;
  const file = event.dataTransfer?.files?.[0] ?? null;
  if (file) {
    review.selectFile(file);
    MessagePlugin.info(`已选择文件：${file.name}`);
  }
}

function loadPreset(preset: DemoContractPreset): void {
  const file = createPresetContractFile(preset);
  review.selectFile(file);
  settings.setReviewPerspective(preset.recommendedPerspective);
  MessagePlugin.success(`已载入示例合同：${preset.name}`);
}

function onPerspectiveChange(value: string | number | boolean): void {
  settings.setReviewPerspective(String(value) as ReviewPerspective);
}

async function onRunSync(): Promise<void> {
  const created = await review.runSyncReview();
  if (created) {
    MessagePlugin.success(`审查完成，共识别 ${created.summary.total} 项风险发现`);
    await router.replace({ name: "workbench", params: { reportId: created.report_id } });
  }
}

async function onSubmitJob(): Promise<void> {
  const job = await review.submitBackgroundJob();
  if (job) {
    MessagePlugin.info(`后台审查任务 ${job.job_id} 已入队`);
  }
}

async function openJobReport(reportId: string): Promise<void> {
  if (await review.loadReport(reportId)) {
    await router.replace({ name: "workbench", params: { reportId } });
  }
}
</script>

<style scoped>
.upload-workspace {
  max-width: 880px;
  margin: 0 auto;
}

.upload-card-head h2 {
  margin: 10px 0 4px;
  font-size: 20px;
}

.upload-card-head p {
  margin: 0;
  font-size: 13px;
  color: var(--td-text-color-secondary);
}

.upload-stack {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.file-drop-zone {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 150px;
  padding: 24px;
  border: 1.5px dashed var(--td-component-border);
  border-radius: var(--td-radius-medium);
  background: var(--td-bg-color-secondarycontainer);
  cursor: pointer;
  transition: all 0.2s ease;
  text-align: center;
}

.file-drop-zone:hover,
.file-drop-zone.drag-over {
  border-color: var(--td-brand-color);
  background: var(--td-brand-color-light);
}

.file-drop-zone.has-file {
  border-color: var(--td-brand-color);
  border-style: solid;
}

.hidden-file-input {
  position: absolute;
  width: 0;
  height: 0;
  opacity: 0;
  pointer-events: none;
}

.drop-icon {
  color: var(--td-brand-color);
}

.drop-title {
  font-size: 15px;
  color: var(--td-text-color-primary);
}

.drop-hint {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.presets-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
  background: var(--td-bg-color-secondarycontainer);
}

.presets-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.presets-title {
  font-size: 13px;
  font-weight: 600;
}

.presets-subtitle {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.presets-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.demo-preset-chip :deep(.t-button__text) {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.perspective-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 12px 14px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
}

.perspective-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.perspective-info small {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.upload-actions {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
}

.progress-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.progress-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}

.progress-steps-bar {
  margin-top: 12px;
}

.job-card-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.job-meta {
  margin: 4px 0 8px;
  font-size: 13px;
  color: var(--td-text-color-secondary);
}

.job-wait-hint {
  margin: 4px 0 10px;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.job-card-actions {
  display: flex;
  gap: 8px;
  margin-top: 8px;
}
</style>

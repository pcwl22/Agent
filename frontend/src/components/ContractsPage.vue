<template>
  <section class="contracts-page">
    <section v-if="error" class="notice error" role="alert">{{ error }}</section>
    <section class="contract-upload-panel">
      <h3>上传并审查合同</h3>
      <p>合同会保存在当前租户下，可以随时查看执行进度和审查报告。</p>
      <div class="contract-upload-controls">
        <label>合同文件<input ref="fileInput" type="file" accept=".pdf,.docx,.txt" :disabled="busy" @change="selectFile" /></label>
        <label>审查视角<select v-model="perspective" :disabled="busy"><option value="neutral">中立</option><option value="party_a">甲方</option><option value="party_b">乙方</option></select></label>
        <button class="primary-button" type="button" :disabled="busy || !selectedFile" @click="uploadAndReview">{{ busy ? "正在提交…" : "上传并开始审查" }}</button>
      </div>
    </section>
    <AgentExecutionPanel v-if="job" :task="task" :busy="busy" @refresh="refreshJob()" @retry="retryJob" @open-report="$emit('openReport', $event)" />
    <section class="contract-list-panel" aria-label="合同列表">
      <div class="section-heading"><h3>合同列表</h3><button class="ghost-button" type="button" :disabled="loading" @click="refreshContracts()">刷新合同</button></div>
      <p v-if="loading && !contracts.length" role="status">正在加载合同…</p>
      <p v-else-if="!contracts.length" class="empty-state">暂无合同，上传第一份合同开始审查。</p>
      <ul v-else class="contract-record-list">
        <li v-for="contract in contracts" :key="contract.contract_id" class="contract-record">
          <div class="contract-record-description"><strong>{{ contract.filename }}</strong><small>{{ formatDate(contract.created_at) }}</small></div>
          <span class="status-chip">{{ contractStatus[contract.status] ?? contract.status }}</span>
          <div class="inline-actions">
            <button v-if="contract.latest_task_id" class="ghost-button" type="button" @click="chooseTask(contract.latest_task_id)">查看进度</button>
            <button v-if="contract.task_status === 'succeeded' && contract.report_id" class="ghost-button" type="button" :disabled="busy" @click="openReport(contract)">查看报告</button>
            <button class="ghost-button" type="button" :disabled="busy || contract.status === 'reviewing'" @click="reviewExisting(contract)">{{ contract.latest_task_id ? "重新审查" : "开始审查" }}</button>
          </div>
        </li>
      </ul>
      <button v-if="hasMore" class="ghost-button" type="button" :disabled="loading" @click="refreshContracts(true)">加载更多</button>
    </section>
  </section>
</template>

<script setup lang="ts">
import { inject, onBeforeUnmount, onMounted, ref, watch, type ComputedRef } from "vue";
import { useRoute, useRouter } from "vue-router";
import type { ApiClient } from "../api";
import type { ContractItem, ReviewPerspective } from "../types";
import { formatDate } from "../utils";
import { useReviewJobPolling } from "../useReviewJobPolling";
import AgentExecutionPanel from "./AgentExecutionPanel.vue";

const emit = defineEmits<{ openReport: [reportId: string] }>();
const client = inject<ComputedRef<ApiClient>>("apiClient")!;
const route = useRoute();
const router = useRouter();
const contracts = ref<ContractItem[]>([]);
const selectedFile = ref<File | null>(null);
const uploadedContract = ref<ContractItem | null>(null);
const reviewKeys = new Map<string, string>();
const fileInput = ref<HTMLInputElement | null>(null);
const perspective = ref<ReviewPerspective>("neutral");
const busy = ref(false), loading = ref(false), error = ref("");
const hasMore = ref(false), cursor = ref<string | null>(null);
let epoch = 0;
let listAbort: AbortController | null = null;
let actionAbort: AbortController | null = null;
const contractStatus = { uploaded: "待审查", reviewing: "审查中", completed: "已完成", failed: "审查失败" };
const polling = useReviewJobPolling(client, {
  taskMode: true, reviewPerspective: perspective, selectedFile, busy,
  navigationScope: { current: () => epoch }, beginOperation: () => { error.value = ""; return epoch; },
  showError: (token, message) => { if (token === epoch) error.value = message; },
  startProgress: () => {}, setProgress: () => {}, finishProgress: () => {}, resetProgress: () => {},
  loadCompletedReport: async () => {}, refreshReports: async () => refreshContracts(),
});
const { job, task, refreshJob, retryJob } = polling;

function selectFile(event: Event) {
  selectedFile.value = (event.target as HTMLInputElement).files?.[0] ?? null;
  uploadedContract.value = null;
}
function showError(err: unknown) {
  if (!(err instanceof DOMException && err.name === "AbortError")) error.value = err instanceof Error ? err.message : "操作失败，请重试";
}
async function refreshContracts(append = false) {
  listAbort?.abort();
  const controller = new AbortController();
  listAbort = controller;
  loading.value = true;
  try {
    const page = await client.value.listContracts(50, append ? cursor.value : null, controller.signal);
    if (controller.signal.aborted) return;
    const existing = new Set(append ? contracts.value.map((item) => item.contract_id) : []);
    contracts.value = [...(append ? contracts.value : []), ...page.items.filter((item) => !existing.has(item.contract_id))];
    hasMore.value = page.has_more;
    cursor.value = page.next_cursor ?? null;
  } catch (err) { if (!controller.signal.aborted) showError(err); }
  finally { if (listAbort === controller) loading.value = false; }
}
async function chooseTask(taskId: string) {
  error.value = "";
  if (route.params.taskId === taskId) polling.watchTask(taskId);
  else await router.replace({ name: "contracts", params: { taskId } });
}
async function act(operation: (signal: AbortSignal) => Promise<void>) {
  if (busy.value) return;
  actionAbort = new AbortController();
  const controller = actionAbort;
  error.value = "";
  busy.value = true;
  try { await operation(controller.signal); }
  catch (err) { if (!controller.signal.aborted) showError(err); }
  finally { if (actionAbort === controller) busy.value = false; }
}
async function start(contract: ContractItem, signal: AbortSignal, onAccepted?: () => void) {
  const intent = `${contract.contract_id}:${perspective.value}`;
  const key = reviewKeys.get(intent) ?? crypto.randomUUID();
  reviewKeys.set(intent, key);
  const result = await client.value.reviewContract(contract.contract_id, perspective.value, signal, key);
  if (signal.aborted) return;
  onAccepted?.();
  reviewKeys.delete(intent);
  await chooseTask(result.task_id);
  if (signal.aborted) return;
  await refreshContracts();
}
async function uploadAndReview() {
  const file = selectedFile.value;
  if (!file) return;
  await act(async (signal) => {
    const contract = uploadedContract.value ?? await client.value.uploadContract(file, signal);
    if (signal.aborted) return;
    uploadedContract.value = contract;
    await refreshContracts();
    if (signal.aborted) return;
    await start(contract, signal, () => {
      selectedFile.value = null;
      uploadedContract.value = null;
      if (fileInput.value) fileInput.value.value = "";
    });
  });
}
async function reviewExisting(contract: ContractItem) { await act((signal) => start(contract, signal)); }
async function openReport(contract: ContractItem) {
  await act(async (signal) => {
    const report = await client.value.getContractReport(contract.contract_id, signal);
    if (!signal.aborted) emit("openReport", report.report_id);
  });
}
watch(() => route.params.taskId, (value) => {
  if (typeof value === "string" && value) polling.watchTask(value);
  else polling.resetJob();
}, { immediate: true });
function stop() { epoch += 1; listAbort?.abort(); actionAbort?.abort(); polling.resetJob(); busy.value = false; }
watch(client, () => { stop(); contracts.value = []; uploadedContract.value = null; reviewKeys.clear(); error.value = ""; void refreshContracts(); });
onMounted(() => void refreshContracts());
onBeforeUnmount(stop);
</script>

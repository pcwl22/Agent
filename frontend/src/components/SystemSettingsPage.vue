<!--
  System settings page.
  Provides right-side controls for API connection, authentication key, and backend health.
-->
<template>
  <section class="content-panel settings-page">
    <div class="panel-head">
      <div>
        <h3>服务配置</h3>
        <p>配置 API 地址、认证密钥，并检测后端、PostgreSQL 与 AI 能力状态。</p>
      </div>
      <div class="inline-actions">
        <button class="outline-icon-button" title="保存配置" @click="$emit('saveSettings')">保存</button>
        <button class="outline-icon-button" title="检测连接" @click="$emit('refreshHealth')">检测</button>
      </div>
    </div>

    <div class="settings-layout">
      <div class="settings-form">
        <label>
          <span>API 地址</span>
          <input :value="apiBase" autocomplete="off" @change="onApiBaseChange" />
        </label>
        <label>
          <span>API Key</span>
          <input
            :value="apiKey"
            autocomplete="off"
            type="password"
            placeholder="本地未启用时可留空"
            @change="onApiKeyChange"
          />
        </label>

        <div class="connection-card" :class="{ ok: Boolean(health), bad: !health }">
          <strong>{{ health ? "后端已连接" : "后端未连接" }}</strong>
          <span v-if="health">{{ health.persistent_store }} · AI {{ health.llm_enabled ? "已启用" : "未启用" }}</span>
          <span v-else>请确认 API 服务和端口配置</span>
        </div>
      </div>

      <div class="settings-status-grid">
        <article v-for="item in statusItems" :key="item.label" class="status-card">
          <span>{{ item.label }}</span>
          <strong>{{ item.value }}</strong>
          <small>{{ item.note }}</small>
        </article>
      </div>
    </div>

    <section class="subsection-panel">
      <div class="panel-head compact">
        <div>
          <h4>企业试点策略</h4>
          <p>权限、隔离、脱敏、留存和审计的当前落地状态。</p>
        </div>
      </div>

      <div class="settings-checklist">
        <div v-for="item in policyItems" :key="item.label">
          <span>{{ item.label }}</span>
          <strong>{{ item.value }}</strong>
        </div>
      </div>
    </section>

    <section class="subsection-panel">
      <div class="panel-head compact">
        <div>
          <h4>运行约束</h4>
          <p>这些限制影响上传、审查任务、持久化和安全策略。</p>
        </div>
      </div>

      <div class="settings-checklist">
        <div v-for="item in checklist" :key="item.label">
          <span>{{ item.label }}</span>
          <strong>{{ item.value }}</strong>
        </div>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { HealthResponse, SecurityPolicy } from "../types";

const props = defineProps<{
  apiBase: string;
  apiKey: string;
  health: HealthResponse | null;
  securityPolicy: SecurityPolicy | null;
}>();

const emit = defineEmits<{
  "update:apiBase": [value: string];
  "update:apiKey": [value: string];
  saveSettings: [];
  refreshHealth: [];
}>();

function onApiBaseChange(event: Event) {
  emit("update:apiBase", (event.target as HTMLInputElement).value);
  emit("saveSettings");
}

function onApiKeyChange(event: Event) {
  emit("update:apiKey", (event.target as HTMLInputElement).value);
  emit("saveSettings");
}

const statusItems = computed(() => [
  {
    label: "后端服务",
    value: props.health?.status ?? "未连接",
    note: props.health ? "健康检查成功" : "等待检测",
  },
  {
    label: "持久化",
    value: props.health?.persistent_store ?? "未知",
    note: props.health ? "报告与任务可恢复" : "连接后显示",
  },
  {
    label: "认证",
    value: props.health?.auth_enabled ? "已启用" : "未启用",
    note: props.health?.auth_enabled ? "请求需携带 API Key" : "本地调试模式",
  },
  {
    label: "AI 能力",
    value: props.health?.llm_enabled ? "已启用" : "未启用",
    note: props.health?.llm_enabled ? "可调用 LLM 初审" : "仅规则与本地能力",
  },
  {
    label: "Span 抽取",
    value: props.health?.span_extraction_available
      ? props.health.span_extraction_provider === "local"
        ? "本地模型"
        : "API 模型"
      : "未启用",
    note: props.health
      ? `${props.health.span_extraction_status || "unknown"} · ${
          props.health.span_extraction_error || props.health.span_extraction_local_model
        }`
      : "连接后显示 provider",
  },
]);

const policyItems = computed(() => [
  {
    label: "鉴权",
    value: props.securityPolicy?.auth_enabled ? "API Key 已启用" : "本地调试",
  },
  {
    label: "租户隔离",
    value: props.securityPolicy?.tenant_isolation ?? "未检测",
  },
  {
    label: "数据脱敏",
    value: props.securityPolicy?.data_redaction ?? "未检测",
  },
  {
    label: "留存策略",
    value: props.securityPolicy?.retention_policy ?? "未检测",
  },
  {
    label: "审计",
    value: props.securityPolicy?.audit_logging ?? "未检测",
  },
]);

const checklist = [
  { label: "支持格式", value: "PDF / DOCX / DOC / TXT" },
  { label: "上传上限", value: "10 MB" },
  { label: "同步审查", value: "立即返回报告" },
  { label: "后台任务", value: "可轮询任务状态" },
  { label: "报告导出", value: "PDF 下载" },
  { label: "审计日志", value: "记录创建、查看、复核操作" },
];
</script>

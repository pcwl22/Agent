<!--
  System settings page.
  Presents local API connection, backend capability status, and deployment policy signals.
-->
<template>
  <section class="content-panel settings-page">
    <div class="settings-hero" :class="{ online: serviceReady, offline: !serviceReady }">
      <div>
        <span class="section-kicker">SYSTEM</span>
        <h3>{{ serviceReady ? "服务连接正常" : health ? "规则服务未就绪" : "服务待连接" }}</h3>
        <p>{{ connectionSummary }}</p>
      </div>
      <div class="settings-hero-actions">
        <button class="primary-button" type="button" @click="$emit('refreshHealth')">检测连接</button>
        <button class="ghost-button" type="button" @click="$emit('saveSettings')">保存配置</button>
      </div>
    </div>

    <div class="settings-layout refined">
      <section class="settings-card settings-config-card">
        <div class="settings-card-head">
          <div>
            <h4>连接配置</h4>
            <p>当前前端会用这组参数访问后端服务。</p>
          </div>
          <span class="status-pill" :class="{ succeeded: serviceReady, failed: !serviceReady }">
            {{ serviceReady ? "已验证" : health ? "不可用" : "未验证" }}
          </span>
        </div>

        <div class="settings-form">
          <label>
            <span>API 地址</span>
            <input
              :value="apiBase"
              autocomplete="off"
              spellcheck="false"
              @input="onApiBaseInput"
              @change="saveConnectionSettings"
            />
          </label>
          <label>
            <span>API Key</span>
            <input
              :value="apiKey"
              autocomplete="off"
              spellcheck="false"
              type="password"
              placeholder="本地调试未启用鉴权时可留空"
              @input="onApiKeyInput"
              @change="saveConnectionSettings"
            />
          </label>
        </div>

        <div class="settings-hint">
          <strong>{{ authHint }}</strong>
          <span>{{ storeHint }}</span>
        </div>
      </section>

      <section class="settings-card">
        <div class="settings-card-head">
          <div>
            <h4>运行状态</h4>
            <p>健康检查返回的后端能力。</p>
          </div>
        </div>

        <div class="settings-status-grid">
          <article v-for="item in statusItems" :key="item.label" class="status-card" :class="item.tone">
            <span>{{ item.label }}</span>
            <strong>{{ item.value }}</strong>
            <small>{{ item.note }}</small>
          </article>
        </div>
      </section>
    </div>

    <section class="settings-card">
      <div class="settings-card-head">
        <div>
          <h4>安全策略</h4>
          <p>用于判断当前环境是否适合企业试点。</p>
        </div>
      </div>

      <div class="settings-policy-grid">
        <article v-for="item in policyItems" :key="item.label">
          <span>{{ item.label }}</span>
          <strong>{{ item.value }}</strong>
          <small>{{ item.note }}</small>
        </article>
      </div>
    </section>

    <section class="settings-card">
      <div class="settings-card-head">
        <div>
          <h4>运行约束</h4>
          <p>上传、审查、导出与迭代相关的固定边界。</p>
        </div>
      </div>

      <div class="settings-checklist refined">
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

const serviceReady = computed(() => Boolean(props.health?.rules_ready && props.health.status === "ok"));

function onApiBaseInput(event: Event) {
  emit("update:apiBase", (event.target as HTMLInputElement).value.trim());
}

function onApiKeyInput(event: Event) {
  emit("update:apiKey", (event.target as HTMLInputElement).value);
}

function saveConnectionSettings() {
  emit("saveSettings");
}

function readablePolicy(value: string | undefined, fallback = "待检测") {
  if (!value) return fallback;
  const labels: Record<string, string> = {
    single_tenant_workspace: "单工作区",
    report_export_and_logs_should_use_redacted_text: "导出与日志需使用脱敏文本",
    local_reports_retained_until_operator_deletes: "本地报告保留至人工删除",
    enabled_when_store_supports_audit_logs: "存储支持时启用",
  };
  return labels[value] ?? value;
}

const connectionSummary = computed(() => {
  if (!props.health) return "请检测后端连接，确认 API 地址、端口和认证密钥是否正确。";
  return `${props.health.persistent_store} 存储 · 规则 ${props.health.rule_count} 条 · AI ${props.health.llm_enabled ? "已启用" : "未启用"} · 鉴权 ${
    props.health.auth_enabled ? "已启用" : "未启用"
  }`;
});

const authHint = computed(() =>
  props.health?.auth_enabled
    ? "后端要求 API Key；密钥仅保存在当前浏览器会话中，关闭会话后清除。"
    : "当前为本地调试模式，API Key 可留空；若填写也只保存在当前会话。",
);

const storeHint = computed(() =>
  props.health ? `当前持久化：${props.health.persistent_store}` : "未检测到后端，配置保存后请重新检测。",
);

const statusItems = computed(() => [
  {
    label: "后端服务",
    value: props.health?.status ?? "未连接",
    note: serviceReady.value ? "健康检查与规则就绪" : props.health ? "基础设施在线，但规则不可用" : "等待检测",
    tone: serviceReady.value ? "good" : "risk",
  },
  {
    label: "规则引擎",
    value: props.health ? `${props.health.rule_count} 条` : "未知",
    note: props.health?.rules_ready ? "至少一条有效规则可执行" : "需要初始化或启用规则",
    tone: props.health?.rules_ready ? "good" : "risk",
  },
  {
    label: "持久化",
    value: props.health?.persistent_store ?? "未知",
    note: props.health ? "报告、任务与样本可按存储能力保留" : "连接后显示",
    tone: props.health ? "neutral" : "muted",
  },
  {
    label: "认证",
    value: props.health?.auth_enabled ? "已启用" : "未启用",
    note: props.health?.auth_enabled ? "请求需携带 API Key" : "适合本地单人调试",
    tone: props.health?.auth_enabled ? "good" : "warn",
  },
  {
    label: "AI 初审",
    value: props.health?.llm_enabled ? "已启用" : "未启用",
    note: props.health?.llm_enabled ? "规则与 LLM 可协同审查" : "当前仅运行规则和本地能力",
    tone: props.health?.llm_enabled ? "good" : "warn",
  },
]);

const policyItems = computed(() => [
  {
    label: "鉴权",
    value: props.securityPolicy?.auth_enabled ? "API Key" : "本地调试",
    note: props.securityPolicy?.auth_enabled ? "接口访问需要密钥" : "未配置服务端密钥",
  },
  {
    label: "租户隔离",
    value: readablePolicy(props.securityPolicy?.tenant_isolation),
    note: "当前按单工作区运行",
  },
  {
    label: "数据脱敏",
    value: readablePolicy(props.securityPolicy?.data_redaction),
    note: "真实样本和日志应避免保存敏感原文",
  },
  {
    label: "留存策略",
    value: readablePolicy(props.securityPolicy?.retention_policy),
    note: "报告删除由操作员触发",
  },
  {
    label: "审计日志",
    value: readablePolicy(props.securityPolicy?.audit_logging),
    note: "依赖当前存储实现",
  },
  {
    label: "外部模型处理",
    value: readablePolicy(props.securityPolicy?.external_llm_processing),
    note: "生产环境需按租户显式授权原文外发",
  },
]);

const checklist = [
  { label: "支持格式", value: "PDF / DOCX / TXT" },
  { label: "上传上限", value: "10 MB" },
  { label: "同步审查", value: "立即返回报告" },
  { label: "后台任务", value: "自动轮询任务状态" },
  { label: "报告导出", value: "PDF 下载" },
  { label: "规则迭代", value: "真实样本、反馈、候选队列联动" },
];
</script>

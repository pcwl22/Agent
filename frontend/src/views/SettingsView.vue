<template>
  <section class="page-container settings-view">
    <t-card :bordered="true" class="settings-hero-card">
      <div class="settings-hero-row">
        <div>
          <t-tag :theme="auth.serviceReady ? 'success' : auth.health ? 'warning' : 'default'" variant="light">
            SYSTEM STATUS
          </t-tag>
          <h2 class="hero-title">
            {{ auth.serviceReady ? "服务连接正常" : auth.health ? "规则服务未就绪" : "服务待连接" }}
          </h2>
          <p class="hero-desc">{{ connectionSummary }}</p>
        </div>
        <div class="hero-actions">
          <t-button theme="primary" :loading="auth.checking" @click="handleRefreshHealth">
            <template #icon><RefreshIcon /></template>
            检测连接
          </t-button>
          <t-button variant="outline" @click="handleSaveSettings">保存配置</t-button>
        </div>
      </div>
    </t-card>

    <t-alert v-if="auth.connectionError" theme="error" :message="auth.connectionError" />

    <div class="settings-grid">
      <t-card title="连接与账号" subtitle="配置后端服务入口及当前会话身份" :bordered="true">
        <template #actions>
          <t-tag :theme="auth.serviceReady ? 'success' : 'warning'" variant="light">
            {{ auth.serviceReady ? "已验证" : auth.health ? "不可用" : "未验证" }}
          </t-tag>
        </template>

        <t-form label-align="top">
          <t-form-item label="API 地址">
            <t-input
              v-model="apiBaseDraft"
              placeholder="/api"
              @change="handleSaveSettings"
            />
          </t-form-item>

          <t-form-item label="外观主题">
            <t-radio-group v-model="themeDraft" variant="default-filled" @change="onThemeChange">
              <t-radio-button value="light">浅色办公</t-radio-button>
              <t-radio-button value="dark">深色护眼</t-radio-button>
            </t-radio-group>
          </t-form-item>

          <div v-if="auth.identity" class="account-box">
            <div class="account-meta">
              <span class="account-label">当前登录账号</span>
              <strong>{{ auth.identity.actor_id }}</strong>
              <small>租户：{{ auth.identity.tenant_id }} · 角色：{{ auth.identity.roles.join("、") || "无角色" }}</small>
            </div>
            <t-button theme="danger" variant="outline" @click="handleLogout">
              <template #icon><LogoutIcon /></template>
              退出登录
            </t-button>
          </div>

          <t-space v-else direction="vertical" class="full-width">
            <t-alert theme="info" message="当前未登录或会话已过期，可前往独立登录页完成认证。" />
            <t-button theme="primary" block @click="goToLogin">前往登录页</t-button>
          </t-space>
        </t-form>

        <div v-if="auth.identity" class="capabilities-panel">
          <span class="cap-title">当前会话 RBAC 权限矩阵</span>
          <div class="cap-tags">
            <t-tag
              v-for="cap in capabilityBadges"
              :key="cap.key"
              :theme="cap.enabled ? 'primary' : 'default'"
              variant="light"
              size="small"
            >
              {{ cap.label }}：{{ cap.enabled ? "允许" : "禁止" }}
            </t-tag>
          </div>
        </div>
      </t-card>

      <SecurityStatusCards
        :health="auth.health"
        :security-policy="auth.securityPolicy"
        :identity="auth.identity"
      />
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { MessagePlugin } from "tdesign-vue-next";
import { LogoutIcon, RefreshIcon } from "tdesign-icons-vue-next";
import SecurityStatusCards from "@/components/settings/SecurityStatusCards.vue";
import { useAuthStore } from "@/stores/auth";
import { useContractsStore } from "@/stores/contracts";
import { useGovernanceStore } from "@/stores/governance";
import { useIterationsStore } from "@/stores/iterations";
import { useReviewStore } from "@/stores/review";
import { useSettingsStore } from "@/stores/settings";
import type { FrontendCapabilities, ThemeMode } from "@/types";

const router = useRouter();
const auth = useAuthStore();
const settings = useSettingsStore();
const reviewStore = useReviewStore();
const contractsStore = useContractsStore();
const governanceStore = useGovernanceStore();
const iterationsStore = useIterationsStore();

const apiBaseDraft = ref(settings.apiBase);
const themeDraft = ref<ThemeMode>(settings.themeMode);

watch(
  () => settings.themeMode,
  (val) => {
    themeDraft.value = val;
  },
);

const connectionSummary = computed(() => {
  if (!auth.health) return "请检测后端连接，确认 API 地址、端口和登录状态是否正确。";
  if (auth.health.rules_ready) {
    return `${auth.health.persistent_store} · ${auth.health.rule_count} 条规则已加载`;
  }
  return "后端已连通，但规则尚未就绪。";
});

const CAPABILITY_LABELS: Array<{ key: keyof FrontendCapabilities; label: string }> = [
  { key: "contract_review", label: "合同审查" },
  { key: "rules_read", label: "规则查看" },
  { key: "rules_test", label: "规则测试" },
  { key: "rules_version_write", label: "规则版本" },
  { key: "rules_break_glass", label: "紧急直改" },
  { key: "evaluation_read", label: "评估查看" },
  { key: "evaluation_write", label: "样本编写" },
  { key: "evaluation_verify", label: "样本验证" },
  { key: "iteration_read", label: "迭代查看" },
  { key: "iteration_evaluate", label: "发起评估" },
  { key: "iteration_approve", label: "审批晋级" },
  { key: "iteration_rollback", label: "生产回滚" },
];

const capabilityBadges = computed(() =>
  CAPABILITY_LABELS.map((item) => ({
    key: item.key,
    label: item.label,
    enabled: Boolean(auth.capabilities?.[item.key]),
  })),
);

function handleSaveSettings(): void {
  settings.setApiBase(apiBaseDraft.value);
  settings.persistAll();
  MessagePlugin.success("系统与审查偏好设置已保存");
}

function onThemeChange(val: string | number | boolean): void {
  settings.setThemeMode(val === "dark" ? "dark" : "light");
}

async function handleRefreshHealth(): Promise<void> {
  settings.setApiBase(apiBaseDraft.value);
  settings.persistAll();
  await auth.refreshHealth();
  if (!auth.connectionError) {
    MessagePlugin.success("后端健康检测通过");
  }
}

async function handleLogout(): Promise<void> {
  reviewStore.clearSession();
  contractsStore.reset();
  governanceStore.reset();
  iterationsStore.reset();
  await auth.logout();
  MessagePlugin.success("已退出登录");
  await router.replace({ name: "login" });
}

function goToLogin(): void {
  void router.push({ name: "login" });
}
</script>

<style scoped>
.settings-hero-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
}

.hero-title {
  margin: 8px 0 4px;
  font-size: 20px;
}

.hero-desc {
  margin: 0;
  color: var(--td-text-color-secondary);
}

.hero-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.settings-grid {
  display: grid;
  grid-template-columns: minmax(300px, 0.9fr) minmax(320px, 1.3fr);
  gap: 16px;
  align-items: start;
}

.account-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
  background: var(--td-bg-color-secondarycontainer);
}

.account-meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.account-label {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.account-meta small {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.full-width {
  width: 100%;
}

.capabilities-panel {
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--td-component-stroke);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.cap-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--td-text-color-secondary);
}

.cap-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

@media (max-width: 960px) {
  .settings-grid {
    grid-template-columns: 1fr;
  }
}
</style>

<template>
  <main class="login-page">
    <section class="login-shell">
      <aside class="login-intro">
        <div class="login-brand">
          <div class="brand-badge">
            <FileSearchIcon size="24" />
          </div>
          <div>
            <h1>合同智能审查与人工复核平台</h1>
            <p>Enterprise Contract Review Workbench</p>
          </div>
        </div>

        <ul class="login-highlights">
          <li>
            <strong>四阶段有状态审查工作流</strong>
            <span>文档解析 → 条款抽取 → 规则与 AI 风险检测 → 报告聚合与证据溯源</span>
          </li>
          <li>
            <strong>左文右审与合规修订 Diff</strong>
            <span>原文条款句内高亮定位，AI 整改建议一键填入并导出修订版合同</span>
          </li>
          <li>
            <strong>规则治理闭环与质量门禁</strong>
            <span>覆盖反馈沉淀、真实样本独立复核、影子评估与原子晋级回滚</span>
          </li>
        </ul>

        <div class="login-status-footer">
          <t-tag :theme="auth.serviceReady ? 'success' : auth.health ? 'warning' : 'default'" variant="light">
            {{ auth.serviceReady ? `后端已就绪 · ${auth.health?.rule_count ?? 0} 条规则` : auth.health ? "规则未就绪" : "等待检测后端状态" }}
          </t-tag>
          <t-button variant="text" size="small" :loading="auth.checking" @click="handleRefreshStatus">
            <template #icon><RefreshIcon /></template>
            刷新状态
          </t-button>
        </div>
      </aside>

      <t-card class="login-form-card" :bordered="true">
        <template #header>
          <div class="login-card-head">
            <div>
              <h2>账号登录</h2>
              <p>使用分配的企业身份登录，系统将按 RBAC 权限开放对应工作区</p>
            </div>
            <t-button
              variant="text"
              shape="square"
              aria-label="切换主题"
              @click="settings.toggleTheme()"
            >
              <template #icon>
                <SunnyIcon v-if="settings.themeMode === 'dark'" />
                <MoonIcon v-else />
              </template>
            </t-button>
          </div>
        </template>

        <t-alert
          v-if="formError"
          theme="error"
          :message="formError"
          close
          class="mb-16"
          @close="formError = ''"
        />

        <t-form label-align="top" @submit="handleLogin">
          <t-form-item label="用户名" name="username">
            <t-input
              v-model.trim="username"
              placeholder="请输入用户名（如 contract-maker-1）"
              autocomplete="username"
              size="large"
            >
              <template #prefix-icon><UserIcon /></template>
            </t-input>
          </t-form-item>

          <t-form-item label="密码" name="password">
            <t-input
              v-model="password"
              type="password"
              placeholder="请输入密码"
              autocomplete="current-password"
              size="large"
              @enter="handleLogin"
            >
              <template #prefix-icon><LockOnIcon /></template>
            </t-input>
          </t-form-item>

          <t-collapse borderless class="api-collapse">
            <t-collapse-panel value="api" header="高级设置：后端 API 地址">
              <t-form-item label="API 地址" name="apiBase">
                <t-input
                  v-model="apiBaseDraft"
                  placeholder="/api"
                  @change="applyApiBase"
                />
              </t-form-item>
            </t-collapse-panel>
          </t-collapse>

          <t-button
            theme="primary"
            type="submit"
            size="large"
            block
            :loading="auth.loginBusy"
            :disabled="!username || !password"
            class="login-submit-btn"
          >
            登录系统
          </t-button>
        </t-form>

        <div class="login-card-footer">
          <t-link theme="primary" @click="goToSettings">查看系统连接与安全策略详情</t-link>
        </div>
      </t-card>
    </section>
  </main>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { MessagePlugin } from "tdesign-vue-next";
import {
  FileSearchIcon,
  LockOnIcon,
  MoonIcon,
  RefreshIcon,
  SunnyIcon,
  UserIcon,
} from "tdesign-icons-vue-next";
import { useAuthStore } from "@/stores/auth";
import { useSettingsStore } from "@/stores/settings";
import { defaultRouteForIdentity } from "@/router/permissions";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const settings = useSettingsStore();

const username = ref("");
const password = ref("");
const apiBaseDraft = ref(settings.apiBase);
const formError = ref("");

function applyApiBase(): void {
  settings.setApiBase(apiBaseDraft.value);
  settings.persistAll();
  void auth.checkPublicHealth();
}

async function handleRefreshStatus(): Promise<void> {
  const result = await auth.checkPublicHealth();
  if (result) {
    MessagePlugin.success(result.rules_ready ? `后端就绪 · ${result.rule_count} 条规则` : "后端已连接，规则未就绪");
  } else if (auth.connectionError) {
    MessagePlugin.warning(auth.connectionError);
  }
}

onMounted(() => {
  if (!auth.health) {
    void auth.checkPublicHealth();
  }
});

async function handleLogin(): Promise<void> {
  if (!username.value || !password.value || auth.loginBusy) return;
  formError.value = "";
  applyApiBase();
  try {
    const identity = await auth.login(username.value, password.value);
    MessagePlugin.success(`欢迎回来，${identity.actor_id}`);
    const redirect = typeof route.query.redirect === "string" ? route.query.redirect : "";
    if (redirect && redirect.startsWith("/") && !redirect.startsWith("/login")) {
      await router.replace(redirect);
    } else {
      await router.replace(defaultRouteForIdentity(identity));
    }
  } catch (err) {
    formError.value = err instanceof Error ? err.message : "登录失败，请检查用户名和密码";
  }
}

function goToSettings(): void {
  void router.push({ name: "settings" });
}
</script>

<style scoped>
.login-page {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 100vh;
  padding: 24px;
  background: radial-gradient(circle at top left, var(--td-brand-color-light) 0%, var(--td-bg-color-page) 48%);
}

.login-shell {
  display: grid;
  grid-template-columns: 1.15fr 1fr;
  gap: 32px;
  width: 100%;
  max-width: 960px;
  align-items: stretch;
}

.login-intro {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 24px;
  padding: 32px;
  border-radius: var(--td-radius-large);
  background: var(--td-bg-color-container);
  border: 1px solid var(--td-component-stroke);
}

.login-brand {
  display: flex;
  align-items: center;
  gap: 14px;
}

.brand-badge {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  border-radius: 12px;
  background: var(--td-brand-color);
  color: #ffffff;
}

.login-brand h1 {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
}

.login-brand p {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.login-highlights {
  display: flex;
  flex-direction: column;
  gap: 16px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.login-highlights li {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-left: 14px;
  border-left: 3px solid var(--td-brand-color);
}

.login-highlights strong {
  font-size: 14px;
  color: var(--td-text-color-primary);
}

.login-highlights span {
  font-size: 13px;
  color: var(--td-text-color-secondary);
  line-height: 1.5;
}

.login-status-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--td-component-stroke);
}

.login-form-card {
  border-radius: var(--td-radius-large);
}

.login-card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  width: 100%;
}

.login-card-head h2 {
  margin: 0;
  font-size: 20px;
}

.login-card-head p {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--td-text-color-secondary);
}

.mb-16 {
  margin-bottom: 16px;
}

.api-collapse {
  margin-bottom: 16px;
}

.login-submit-btn {
  margin-top: 8px;
}

.login-card-footer {
  margin-top: 16px;
  text-align: center;
}

@media (max-width: 820px) {
  .login-shell {
    grid-template-columns: 1fr;
  }

  .login-intro {
    padding: 20px;
  }
}
</style>

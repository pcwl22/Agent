<template>
  <t-layout class="app-shell-layout">
    <t-aside
      class="app-aside hide-on-mobile"
      :width="settings.sidebarCollapsed ? '64px' : '224px'"
    >
      <div class="brand-header" :class="{ collapsed: settings.sidebarCollapsed }">
        <div class="brand-logo">
          <FileSearchIcon size="20" />
        </div>
        <div v-show="!settings.sidebarCollapsed" class="brand-text">
          <span class="brand-name">合同智能审查</span>
          <span class="brand-sub">Contract Agent Pro</span>
        </div>
      </div>

      <t-menu
        class="app-sidebar-menu"
        :theme="settings.themeMode"
        :value="activeNav"
        :collapsed="settings.sidebarCollapsed"
        @change="onNavSelect"
      >
        <t-menu-item
          v-for="item in visibleMenuItems"
          :key="item.key"
          :value="item.key"
        >
          <template #icon>
            <component :is="item.icon" />
          </template>
          {{ item.label }}
        </t-menu-item>
      </t-menu>

      <div class="aside-footer">
        <t-button
          variant="text"
          shape="square"
          :aria-label="settings.sidebarCollapsed ? '展开侧边栏' : '收起侧边栏'"
          @click="settings.toggleSidebar()"
        >
          <template #icon>
            <MenuUnfoldIcon v-if="settings.sidebarCollapsed" />
            <MenuFoldIcon v-else />
          </template>
        </t-button>
      </div>
    </t-aside>

    <t-layout class="app-main-layout">
      <t-header class="app-top-header">
        <div class="header-left">
          <t-button
            class="mobile-nav-trigger"
            variant="text"
            shape="square"
            aria-label="打开导航菜单"
            @click="mobileMenuOpen = true"
          >
            <template #icon><ViewListIcon /></template>
          </t-button>
          <t-breadcrumb>
            <t-breadcrumb-item>合同智能审查平台</t-breadcrumb-item>
            <t-breadcrumb-item>{{ currentTitle }}</t-breadcrumb-item>
          </t-breadcrumb>
        </div>

        <div class="header-right">
          <t-tag
            :theme="auth.serviceReady ? 'success' : auth.health ? 'warning' : 'default'"
            variant="light"
            size="small"
            class="hide-on-mobile"
          >
            {{ auth.serviceReady ? "规则服务就绪" : auth.health ? "规则未就绪" : "连接待检测" }}
          </t-tag>

          <t-tooltip :content="settings.themeMode === 'dark' ? '切换浅色模式' : '切换深色模式'">
            <t-button
              variant="text"
              shape="square"
              :aria-label="settings.themeMode === 'dark' ? '切换浅色模式' : '切换深色模式'"
              data-testid="theme-toggle-btn"
              @click="settings.toggleTheme()"
            >
              <template #icon>
                <SunnyIcon v-if="settings.themeMode === 'dark'" />
                <MoonIcon v-else />
              </template>
            </t-button>
          </t-tooltip>

          <t-dropdown
            v-if="auth.identity"
            :options="userMenuOptions"
            :min-column-width="220"
            :max-column-width="380"
            @click="onUserAction"
          >
            <t-button variant="text" class="user-menu-btn">
              <template #icon><UserIcon /></template>
              <span class="hide-on-mobile">{{ auth.identity.actor_id }}</span>
            </t-button>
          </t-dropdown>
          <t-button v-else theme="primary" variant="outline" size="small" @click="goToLogin">
            <template #icon><LoginIcon /></template>
            登录
          </t-button>
        </div>
      </t-header>

      <t-content class="app-content-area">
        <RouterView />
      </t-content>
    </t-layout>

    <t-drawer
      v-model:visible="mobileMenuOpen"
      placement="left"
      size="240px"
      header="合同智能审查"
      :footer="false"
    >
      <t-menu
        :theme="settings.themeMode"
        :value="activeNav"
        @change="onMobileNavSelect"
      >
        <t-menu-item
          v-for="item in visibleMenuItems"
          :key="item.key"
          :value="item.key"
        >
          <template #icon>
            <component :is="item.icon" />
          </template>
          {{ item.label }}
        </t-menu-item>
      </t-menu>
    </t-drawer>
  </t-layout>
</template>

<script setup lang="ts">
import { computed, ref, type Component } from "vue";
import { useRoute, useRouter } from "vue-router";
import { MessagePlugin, type DropdownOption } from "tdesign-vue-next";
import {
  ControlPlatformIcon,
  FileCopyIcon,
  FileSearchIcon,
  FolderOpenIcon,
  LoginIcon,
  MenuFoldIcon,
  MenuUnfoldIcon,
  MoonIcon,
  RefreshIcon,
  SunnyIcon,
  SystemSettingIcon,
  UserIcon,
  ViewListIcon,
} from "tdesign-icons-vue-next";
import { useAuthStore } from "@/stores/auth";
import { useContractsStore } from "@/stores/contracts";
import { useGovernanceStore } from "@/stores/governance";
import { useIterationsStore } from "@/stores/iterations";
import { useReviewStore } from "@/stores/review";
import { useSettingsStore } from "@/stores/settings";
import { accessibleGovernanceSections, visibleNavKeys } from "@/router/permissions";
import type { AppNavKey } from "@/types";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const settings = useSettingsStore();
const reviewStore = useReviewStore();
const contractsStore = useContractsStore();
const governanceStore = useGovernanceStore();
const iterationsStore = useIterationsStore();

const mobileMenuOpen = ref(false);

const NAV_ITEMS: Array<{ key: AppNavKey; label: string; icon: Component }> = [
  { key: "workbench", label: "审查工作台", icon: FileSearchIcon },
  { key: "contracts", label: "合同与任务", icon: FileCopyIcon },
  { key: "reports", label: "报告归档", icon: FolderOpenIcon },
  { key: "governance", label: "规则治理中心", icon: ControlPlatformIcon },
  { key: "iterations", label: "迭代控制台", icon: RefreshIcon },
  { key: "settings", label: "系统设置", icon: SystemSettingIcon },
];

const visibleMenuItems = computed(() => {
  const allowed = new Set(visibleNavKeys(auth.identity));
  return NAV_ITEMS.filter((item) => allowed.has(item.key));
});

const activeNav = computed<AppNavKey>(() => (route.meta.navKey as AppNavKey) ?? "workbench");
const currentTitle = computed<string>(() => (route.meta.title as string) ?? "审查工作台");

const userMenuOptions = computed(() => [
  { content: `租户：${auth.identity?.tenant_id ?? "-"}`, value: "tenant", disabled: true },
  { content: `角色：${auth.identity?.roles.join("、") || "无"}`, value: "roles", disabled: true },
  { content: "系统设置", value: "settings", divider: true },
  { content: "退出登录", value: "logout", theme: "error" as const },
]);

async function navigateByKey(key: AppNavKey): Promise<void> {
  if (key === "governance") {
    const sections = accessibleGovernanceSections(auth.identity);
    await router.push({ name: "governance", params: { section: sections[0] ?? "library" } });
    return;
  }
  await router.push({ name: key });
}

function onNavSelect(val: string | number): void {
  void navigateByKey(String(val) as AppNavKey);
}

function onMobileNavSelect(val: string | number): void {
  mobileMenuOpen.value = false;
  void navigateByKey(String(val) as AppNavKey);
}

async function onUserAction(option: DropdownOption): Promise<void> {
  if (option.value === "settings") {
    await router.push({ name: "settings" });
    return;
  }
  if (option.value === "logout") {
    reviewStore.clearSession();
    contractsStore.reset();
    governanceStore.reset();
    iterationsStore.reset();
    await auth.logout();
    MessagePlugin.success("已安全退出登录");
    await router.replace({ name: "login" });
  }
}

function goToLogin(): void {
  void router.push({ name: "login" });
}
</script>

<style scoped>
.app-shell-layout {
  min-height: 100vh;
}

.app-aside {
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  border-right: 1px solid var(--td-component-stroke);
  background: var(--td-bg-color-container);
  transition: width 0.2s cubic-bezier(0.38, 0, 0.24, 1);
}

.brand-header {
  display: flex;
  align-items: center;
  gap: 10px;
  height: var(--app-header-height);
  padding: 0 16px;
  border-bottom: 1px solid var(--td-component-stroke);
}

.brand-header.collapsed {
  justify-content: center;
  padding: 0;
}

.brand-logo {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border-radius: 8px;
  background: var(--td-brand-color);
  color: #ffffff;
  flex-shrink: 0;
}

.brand-text {
  display: flex;
  flex-direction: column;
  line-height: 1.25;
  overflow: hidden;
}

.brand-name {
  font-size: 14px;
  font-weight: 700;
  color: var(--td-text-color-primary);
  white-space: nowrap;
}

.brand-sub {
  font-size: 11px;
  color: var(--td-text-color-secondary);
  white-space: nowrap;
}

.app-sidebar-menu {
  flex: 1;
  width: 100% !important;
  border-right: none;
}

.aside-footer {
  display: flex;
  justify-content: flex-end;
  padding: 8px 12px;
  border-top: 1px solid var(--td-component-stroke);
}

.app-main-layout {
  flex: 1;
  min-width: 0;
  overflow-x: clip;
  background: var(--td-bg-color-page);
}

.app-top-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  height: var(--app-header-height);
  padding: 0 20px;
  background: var(--td-bg-color-container);
  border-bottom: 1px solid var(--td-component-stroke);
}

.header-left,
.header-right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.mobile-nav-trigger {
  display: none;
}

.app-content-area {
  padding: 20px;
  min-width: 0;
}

@media (max-width: 768px) {
  .mobile-nav-trigger {
    display: inline-flex;
  }

  .app-content-area {
    padding: 12px;
  }

  .app-top-header {
    padding: 0 12px;
  }
}
</style>

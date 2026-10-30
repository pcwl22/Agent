<!--
  Sidebar navigation.
  Keeps primary product navigation stateless and emits the selected workspace page.
-->
<template>
  <nav ref="navRoot" class="product-nav" aria-label="合同审查平台导航">
    <button
      v-for="item in visiblePrimaryItems"
      :key="item.value"
      :class="['nav-item', { active: activeMenu === item.value }]"
      type="button"
      @click="$emit('select', item.value)"
    >
      <component :is="item.icon" class="nav-icon" :size="17" :stroke-width="1.8" aria-hidden="true" />
      <span>{{ item.label }}</span>
      <span v-if="activeMenu === item.value" class="nav-active-dot" aria-hidden="true"></span>
    </button>

    <button
      :class="['nav-item', { active: activeMenu === 'settings' }]"
      type="button"
      @click="$emit('select', 'settings')"
    >
      <Settings2 class="nav-icon" :size="17" :stroke-width="1.8" aria-hidden="true" />
      <span>系统设置</span>
      <span v-if="activeMenu === 'settings'" class="nav-active-dot" aria-hidden="true"></span>
    </button>
  </nav>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import {
  Archive,
  ChartNoAxesColumnIncreasing,
  ClipboardCheck,
  FlaskConical,
  Gauge,
  GitBranch,
  ListChecks,
  MessageSquareMore,
  ScanSearch,
  Settings2,
  ShieldCheck,
  TestTube,
} from "@lucide/vue";

import { visibleMenus } from "../navigationPolicy";
import type { AuthMeResponse, SidebarMenuKey } from "../types";

interface NavItem {
  label: string;
  value: SidebarMenuKey;
  icon: typeof ScanSearch;
}

const props = defineProps<{
  activeMenu: SidebarMenuKey;
  identity: AuthMeResponse | null;
}>();

const navRoot = ref<HTMLElement | null>(null);

defineEmits<{
  select: [value: SidebarMenuKey];
}>();

const primaryItems: NavItem[] = [
  { label: "审查工作台", value: "workbench", icon: ScanSearch },
  { label: "报告归档", value: "reports", icon: Archive },
  { label: "合同与任务", value: "contracts", icon: ListChecks },
  { label: "规则库管理", value: "rules-library", icon: ShieldCheck },
  { label: "测试文本", value: "rules-test", icon: TestTube },
  { label: "规则候选队列", value: "rules-candidates", icon: ListChecks },
  { label: "真实样本验证", value: "rules-real-samples", icon: ClipboardCheck },
  { label: "人工反馈沉淀", value: "rules-feedback", icon: MessageSquareMore },
  { label: "覆盖矩阵", value: "rules-coverage", icon: ChartNoAxesColumnIncreasing },
  { label: "评估仪表盘", value: "rules-evaluation", icon: Gauge },
  { label: "迭代控制台", value: "iterations", icon: GitBranch },
];

const visiblePrimaryItems = computed(() => {
  const allowed = new Set(visibleMenus(props.identity));
  return primaryItems.filter((item) => allowed.has(item.value));
});

watch(
  () => props.activeMenu,
  async () => {
    await nextTick();
    navRoot.value?.querySelector<HTMLElement>(".nav-item.active")
      ?.scrollIntoView({ block: "nearest", inline: "nearest" });
  },
  { immediate: true },
);
</script>

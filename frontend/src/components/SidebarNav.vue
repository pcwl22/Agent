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
      <span>{{ item.label }}</span>
    </button>

    <button
      :class="['nav-item', { active: activeMenu === 'settings' }]"
      type="button"
      @click="$emit('select', 'settings')"
    >
      <span>系统设置</span>
    </button>
  </nav>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";

import { visibleMenus } from "../navigationPolicy";
import type { AuthMeResponse, SidebarMenuKey } from "../types";

interface NavItem {
  label: string;
  value: SidebarMenuKey;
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
  { label: "审查工作台", value: "workbench" },
  { label: "报告归档", value: "reports" },
  { label: "规则库管理", value: "rules-library" },
  { label: "测试文本", value: "rules-test" },
  { label: "规则候选队列", value: "rules-candidates" },
  { label: "真实样本验证", value: "rules-real-samples" },
  { label: "人工反馈沉淀", value: "rules-feedback" },
  { label: "覆盖矩阵", value: "rules-coverage" },
  { label: "评估仪表盘", value: "rules-evaluation" },
  { label: "迭代控制台", value: "iterations" },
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

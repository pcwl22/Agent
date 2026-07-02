<!--
  Sidebar navigation.
  Keeps primary product navigation stateless and emits the selected workspace page.
-->
<template>
  <nav class="product-nav" aria-label="合同审查平台导航">
    <button
      v-for="item in navItems"
      :key="item.value"
      :class="['nav-item', { active: activeMenu === item.value }]"
      type="button"
      @click="$emit('select', item.value)"
    >
      <span>{{ item.label }}</span>
    </button>
  </nav>
</template>

<script setup lang="ts">
import type { SidebarMenuKey } from "../types";

interface NavItem {
  label: string;
  value: SidebarMenuKey;
}

defineProps<{
  activeMenu: SidebarMenuKey;
}>();

defineEmits<{
  select: [value: SidebarMenuKey];
}>();

const navItems: NavItem[] = [
  { label: "审查工作台", value: "workbench" },
  { label: "报告归档", value: "reports" },
  { label: "规则模型", value: "rules" },
  { label: "系统设置", value: "settings" },
];
</script>

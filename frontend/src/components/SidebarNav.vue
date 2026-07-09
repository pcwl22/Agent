<!--
  Sidebar navigation.
  Keeps primary product navigation stateless and emits the selected workspace page.
-->
<template>
  <nav class="product-nav" aria-label="合同审查平台导航">
    <button
      v-for="item in primaryItems"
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

const primaryItems: NavItem[] = [
  { label: "审查工作台", value: "workbench" },
  { label: "报告归档", value: "reports" },
  { label: "规则库管理", value: "rules-library" },
  { label: "测试文本", value: "rules-test" },
  { label: "规则候选队列", value: "rules-candidates" },
  { label: "真实样本验证", value: "rules-real-samples" },
  { label: "人工反馈沉淀", value: "rules-feedback" },
  { label: "覆盖矩阵", value: "rules-coverage" },
  { label: "Span 抽取模型", value: "rules-span" },
  { label: "评估仪表盘", value: "rules-evaluation" },
];
</script>

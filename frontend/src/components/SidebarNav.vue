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

    <section class="nav-group">
      <button
        :class="['nav-item', 'nav-group-trigger', { active: rulesActive, expanded: rulesOpen }]"
        type="button"
        aria-controls="rules-subnav"
        :aria-expanded="rulesOpen"
        @click="toggleRulesGroup"
      >
        <span>规则模型</span>
        <span class="nav-chevron">⌄</span>
      </button>
      <div v-show="rulesOpen" id="rules-subnav" class="subnav">
        <button
          v-for="item in ruleItems"
          :key="item.value"
          :class="['subnav-item', { active: activeMenu === item.value }]"
          type="button"
          @click="$emit('select', item.value)"
        >
          {{ item.label }}
        </button>
      </div>
    </section>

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
import { computed, ref, watch } from "vue";
import type { SidebarMenuKey } from "../types";

interface NavItem {
  label: string;
  value: SidebarMenuKey;
}

const props = defineProps<{
  activeMenu: SidebarMenuKey;
}>();

const emit = defineEmits<{
  select: [value: SidebarMenuKey];
}>();

const primaryItems: NavItem[] = [
  { label: "审查工作台", value: "workbench" },
  { label: "报告归档", value: "reports" },
];

const ruleItems: NavItem[] = [
  { label: "规则库管理", value: "rules-library" },
  { label: "Span 抽取模型", value: "rules-span" },
  { label: "评估仪表盘", value: "rules-evaluation" },
];

const rulesActive = computed(() => props.activeMenu.startsWith("rules-"));
const rulesOpen = ref(rulesActive.value);

watch(rulesActive, (active) => {
  if (active) rulesOpen.value = true;
});

function toggleRulesGroup() {
  rulesOpen.value = !rulesOpen.value;
  if (!rulesActive.value) {
    emit("select", "rules-library");
  }
}
</script>

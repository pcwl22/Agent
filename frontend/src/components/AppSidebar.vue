<!--
  Application sidebar.
  Displays product branding and primary navigation only; page content is rendered in the workspace.
-->
<template>
  <aside class="sidebar" aria-label="合同审查控制台">
    <section class="brand">
      <div class="brand-mark" aria-hidden="true">
        <ScanSearch :size="21" :stroke-width="1.8" />
      </div>
      <div>
        <h1>合同智能审查</h1>
        <p>规则引擎 / AI 初审 / 人工复核</p>
      </div>
    </section>

    <SidebarNav :active-menu="activeMenu" :identity="identity" @select="$emit('selectMenu', $event)" />

    <footer class="sidebar-version">Contract Review Agent · Pro</footer>
  </aside>
</template>

<script setup lang="ts">
import { ScanSearch } from "@lucide/vue";
import SidebarNav from "./SidebarNav.vue";
import type { AuthMeResponse, SidebarMenuKey } from "../types";

defineProps<{
  activeMenu: SidebarMenuKey;
  identity: AuthMeResponse | null;
}>();

defineEmits<{
  selectMenu: [value: SidebarMenuKey];
}>();
</script>

<template>
  <t-config-provider>
    <RouterView />
  </t-config-provider>
</template>

<script setup lang="ts">
import { onMounted } from "vue";
import { useSettingsStore } from "@/stores/settings";

const settings = useSettingsStore();

onMounted(() => {
  settings.applyTheme();
});
</script>

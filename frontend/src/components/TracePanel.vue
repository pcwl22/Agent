<!--
  frontend/src/components/TracePanel.vue
  Component purpose: UI module for the contract review platform. Keep props and emits explicit.
-->
<template>
  <details class="trace">
    <summary>执行轨迹</summary>
    <div v-for="step in trace" :key="`${step.step}-${step.timestamp}`">
      <strong>{{ step.step }}</strong>
      <span>{{ step.detail }}</span>
      <small v-if="step.duration_ms">{{ Math.round(step.duration_ms) }}ms</small>
    </div>
  </details>
</template>

<script setup lang="ts">
import type { ReviewReport } from "../types";

defineProps<{
  trace: ReviewReport["trace"];
}>();
</script>

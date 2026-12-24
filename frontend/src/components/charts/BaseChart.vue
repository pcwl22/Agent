<template>
  <div ref="containerRef" class="base-chart-container" :style="{ height }" />
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import * as echarts from "echarts/core";
import { LineChart, PieChart } from "echarts/charts";
import { GridComponent, LegendComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { EChartsCoreOption } from "echarts/core";
import { useSettingsStore } from "@/stores/settings";

echarts.use([LineChart, PieChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer]);

const props = withDefaults(
  defineProps<{
    option: EChartsCoreOption;
    height?: string;
  }>(),
  { height: "240px" },
);

const containerRef = ref<HTMLDivElement | null>(null);
const settings = useSettingsStore();

let chart: echarts.ECharts | null = null;
let resizeObserver: ResizeObserver | null = null;

function initOrRender(): void {
  if (!containerRef.value) return;
  if (!chart) {
    chart = echarts.init(containerRef.value, settings.themeMode === "dark" ? "dark" : undefined, {
      renderer: "canvas",
    });
  }
  chart.setOption(
    {
      backgroundColor: "transparent",
      ...props.option,
    },
    true,
  );
}

function recreateForTheme(): void {
  if (chart) {
    chart.dispose();
    chart = null;
  }
  initOrRender();
}

watch(
  () => props.option,
  () => initOrRender(),
  { deep: true },
);

watch(
  () => settings.themeMode,
  () => recreateForTheme(),
);

onMounted(() => {
  initOrRender();
  if (containerRef.value && typeof ResizeObserver !== "undefined") {
    resizeObserver = new ResizeObserver(() => {
      chart?.resize();
    });
    resizeObserver.observe(containerRef.value);
  }
});

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  resizeObserver = null;
  chart?.dispose();
  chart = null;
});
</script>

<style scoped>
.base-chart-container {
  width: 100%;
  min-width: 0;
}
</style>

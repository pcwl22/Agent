<template>
  <BaseChart :option="chartOption" :height="height" />
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { EChartsCoreOption } from "echarts/core";
import BaseChart from "./BaseChart.vue";

const props = withDefaults(
  defineProps<{
    high: number;
    medium: number;
    low: number;
    info: number;
    height?: string;
  }>(),
  { height: "160px" },
);

const chartOption = computed<EChartsCoreOption>(() => {
  const total = props.high + props.medium + props.low + props.info;
  return {
    tooltip: { trigger: "item", formatter: "{b}: {c} ({d}%)" },
    legend: {
      orient: "vertical",
      right: 4,
      top: "center",
      itemWidth: 10,
      itemHeight: 10,
      textStyle: { fontSize: 12 },
    },
    series: [
      {
        name: "风险分布",
        type: "pie",
        radius: ["48%", "74%"],
        center: ["34%", "50%"],
        avoidLabelOverlap: true,
        label: {
          show: true,
          position: "center",
          formatter: () => `{val|${total}}\n{lbl|总发现}`,
          rich: {
            val: { fontSize: 20, fontWeight: 700, lineHeight: 24 },
            lbl: { fontSize: 11, color: "#888" },
          },
        },
        data: [
          { value: props.high, name: "高危", itemStyle: { color: "#d54941" } },
          { value: props.medium, name: "中危", itemStyle: { color: "#e37318" } },
          { value: props.low, name: "低危", itemStyle: { color: "#0052d9" } },
          { value: props.info, name: "提示", itemStyle: { color: "#8b8d98" } },
        ],
      },
    ],
  };
});
</script>

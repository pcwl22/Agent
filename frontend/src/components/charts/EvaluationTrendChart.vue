<template>
  <BaseChart :option="chartOption" :height="height" />
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { EChartsCoreOption } from "echarts/core";
import type { EvaluationTrendItem } from "@/types";
import { formatDate } from "@/utils/format";
import BaseChart from "./BaseChart.vue";

const props = withDefaults(
  defineProps<{
    trend: EvaluationTrendItem[];
    height?: string;
  }>(),
  { height: "260px" },
);

const chartOption = computed<EChartsCoreOption>(() => {
  const ordered = props.trend.slice().reverse();
  const labels = ordered.map((item) => formatDate(item.created_at, "short"));
  const recallData = ordered.map((item) => Math.round(item.average_recall * 100));
  const missedData = ordered.map((item) => item.missed);
  const violationsData = ordered.map((item) => item.violations);

  return {
    tooltip: { trigger: "axis" },
    legend: { top: 0, data: ["平均召回率 (%)", "漏报数", "违规命中数"] },
    grid: { left: 42, right: 42, top: 38, bottom: 26 },
    xAxis: { type: "category", data: labels, boundaryGap: false },
    yAxis: [
      { type: "value", name: "召回率 %", min: 0, max: 100 },
      { type: "value", name: "问题数", minInterval: 1 },
    ],
    series: [
      {
        name: "平均召回率 (%)",
        type: "line",
        smooth: true,
        data: recallData,
        itemStyle: { color: "#0052d9" },
        areaStyle: { color: "rgba(0, 82, 217, 0.14)" },
      },
      {
        name: "漏报数",
        type: "line",
        yAxisIndex: 1,
        smooth: true,
        data: missedData,
        itemStyle: { color: "#e37318" },
      },
      {
        name: "违规命中数",
        type: "line",
        yAxisIndex: 1,
        smooth: true,
        data: violationsData,
        itemStyle: { color: "#d54941" },
      },
    ],
  };
});
</script>

<!--
  Rules and model page.
  Summarizes rule coverage, span extraction, and CUAD evaluation modules in the workspace.
-->
<template>
  <section class="content-panel">
    <div class="panel-head">
      <div>
        <h3>规则模型</h3>
        <p>管理规则覆盖、模型抽取和 CUAD 样本评估能力。</p>
      </div>
    </div>

    <div class="metric-strip">
      <article v-for="metric in metrics" :key="metric.label" class="mini-metric">
        <span>{{ metric.label }}</span>
        <strong>{{ metric.value }}</strong>
        <small>{{ metric.note }}</small>
      </article>
    </div>

    <section class="model-choice-panel">
      <div>
        <h4>审查模型选择</h4>
        <p>选择后会应用到下一次同步审查或后台任务。</p>
      </div>
      <div class="segmented-control" role="radiogroup" aria-label="审查模型选择">
        <button
          type="button"
          :class="{ active: selectedModel === 'standard' }"
          role="radio"
          :aria-checked="selectedModel === 'standard'"
          @click="selectModel('standard')"
        >
          标准审查
        </button>
        <button
          type="button"
          :class="{ active: selectedModel === 'span' }"
          role="radio"
          :aria-checked="selectedModel === 'span'"
          @click="selectModel('span')"
        >
          Span 抽取模型
        </button>
      </div>
      <p class="model-choice-note">
        {{ selectedModel === "span" ? spanChoiceText : "当前使用规则引擎与 LLM 初审，不额外执行 Span 证据定位。" }}
      </p>
    </section>

    <div class="module-grid">
      <article v-for="module in modules" :key="module.title" :class="['module-card', { active: module.active }]">
        <div class="module-card-head">
          <div class="module-title-line">
            <strong>{{ module.title }}</strong>
            <span
              v-if="module.recommended"
              class="recommend-bubble"
              tabindex="0"
              :aria-label="module.recommendation"
            >
              说明
              <span class="recommend-tip" role="tooltip">{{ module.recommendation }}</span>
            </span>
          </div>
          <span :class="['status-pill', module.statusClass]">{{ module.status }}</span>
        </div>
        <p>{{ module.description }}</p>
        <ul class="compact-list">
          <li v-for="item in module.items" :key="item">{{ item }}</li>
        </ul>
      </article>
    </div>

    <section class="subsection-panel">
      <div class="panel-head compact">
        <div>
          <h4>覆盖矩阵</h4>
          <p>按风险主题查看当前检测来源与建议的下一步补强方向。</p>
        </div>
      </div>

      <div class="coverage-table" role="table" aria-label="规则覆盖矩阵">
        <div class="coverage-row header" role="row">
          <span role="columnheader">风险主题</span>
          <span role="columnheader">当前来源</span>
          <span role="columnheader">覆盖状态</span>
          <span role="columnheader">下一步</span>
        </div>
        <div v-for="row in coverageRows" :key="row.topic" class="coverage-row" role="row">
          <strong role="cell">{{ row.topic }}</strong>
          <span role="cell">{{ row.source }}</span>
          <span role="cell"><mark :class="row.levelClass">{{ row.level }}</mark></span>
          <span role="cell">{{ row.next }}</span>
        </div>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { HealthResponse, ReviewModelMode } from "../types";

const props = defineProps<{
  selectedModel: ReviewModelMode;
  health: HealthResponse | null;
}>();

const emit = defineEmits<{
  "update:selectedModel": [value: ReviewModelMode];
}>();

const spanChoiceText = computed(() =>
  props.health?.span_extraction_available
    ? "当前选择 Span 抽取模型：审查时会额外定位 CUAD 风格证据片段，并写入报告 trace。"
    : "当前选择 Span 抽取模型：需要配置模型 API Key；未配置时会优雅降级并在 trace 中记录。",
);

function selectModel(value: ReviewModelMode) {
  emit("update:selectedModel", value);
  localStorage.setItem("contract-agent-review-model", value);
}

const metrics = [
  { label: "规则文件", value: "3", note: "presence / patterns / CUAD" },
  { label: "样本集", value: "CUAD", note: "原文抽样与问答标注" },
  { label: "证据链", value: "Span", note: "条款定位与引用复核" },
];

const modules = [
  {
    title: "规则库",
    status: "启用",
    statusClass: "succeeded",
    active: true,
    description: "合同风险规则与正则覆盖，适合沉淀确定性风险。",
    items: ["必备条款缺失检测", "付款、违约、责任限制模式", "CUAD 原文正则扩展"],
  },
  {
    title: "Span 抽取模型",
    status: "待接入",
    statusClass: "queued",
    active: false,
    recommended: true,
    recommendation: "说明：它能直接定位风险条款原文，减少只靠正则带来的漏报和证据不准。",
    description: "抽取条款证据范围，补足规则无法覆盖的语义风险。",
    items: ["定位相关片段", "输出 answer_start / text", "与人工复核结果对齐"],
  },
  {
    title: "CUAD 评估",
    status: "可运行",
    statusClass: "succeeded",
    active: false,
    description: "对真实合同样本做命中率、误报、漏报复盘。",
    items: ["按问题类别评估召回", "抽样扩充正则", "记录漏报主题"],
  },
];

const coverageRows = [
  {
    topic: "付款与最低承诺",
    source: "patterns + CUAD",
    level: "较高",
    levelClass: "good",
    next: "继续补充行业表达",
  },
  {
    topic: "终止、转让、控制权变更",
    source: "patterns",
    level: "中等",
    levelClass: "warn",
    next: "加入 Span 抽取验证",
  },
  {
    topic: "知识产权许可",
    source: "CUAD patterns",
    level: "中等",
    levelClass: "warn",
    next: "补充许可限制类型",
  },
  {
    topic: "责任上限与赔偿",
    source: "patterns + presence",
    level: "较高",
    levelClass: "good",
    next: "拆分例外责任",
  },
  {
    topic: "保险、审计、第三方受益",
    source: "presence",
    level: "待加强",
    levelClass: "risk",
    next: "从 CUAD 原文抽样扩展",
  },
];
</script>

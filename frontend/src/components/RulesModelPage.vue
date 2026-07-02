<!--
  Rules and model page.
  Summarizes rule coverage, span extraction, and CUAD evaluation modules in the workspace.
-->
<template>
  <section class="content-panel">
    <div class="panel-head">
      <div>
        <h3>{{ sectionTitle }}</h3>
        <p>{{ sectionDescription }}</p>
      </div>
    </div>

    <div v-if="activeSection === 'span'" class="metric-strip">
      <article v-for="metric in metrics" :key="metric.label" class="mini-metric">
        <span>{{ metric.label }}</span>
        <strong>{{ metric.value }}</strong>
        <small>{{ metric.note }}</small>
      </article>
    </div>

    <section v-if="activeSection === 'span'" class="model-choice-panel">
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
      <div class="runtime-grid">
        <article v-for="item in runtimeItems" :key="item.label" class="runtime-card">
          <span>{{ item.label }}</span>
          <strong>{{ item.value }}</strong>
          <small>{{ item.note }}</small>
        </article>
      </div>
    </section>

    <div v-if="activeSection === 'span'" class="module-grid">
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

    <section v-if="activeSection === 'library'" class="subsection-panel">
      <div class="panel-head compact">
        <div>
          <h4>规则库管理</h4>
          <p>按中文/英文、通用/专属和合同类型筛选运行时规则，支持启停、编辑建议和样本测试。</p>
        </div>
        <div class="inline-actions">
          <button class="outline-icon-button" type="button" @click="loadRules">刷新</button>
          <button class="outline-icon-button" type="button" @click="saveRuleVersion">保存版本</button>
        </div>
      </div>

      <div class="rules-workspace">
        <div class="rule-list-panel">
          <div class="rule-language-filter" role="radiogroup" aria-label="规则语言筛选">
            <button
              v-for="option in languageOptions"
              :key="option.value"
              :class="{ active: ruleLanguageFilter === option.value }"
              type="button"
              role="radio"
              :aria-checked="ruleLanguageFilter === option.value"
              @click="ruleLanguageFilter = option.value"
            >
              {{ option.label }}
            </button>
          </div>
          <div class="rule-language-filter" role="radiogroup" aria-label="规则范围筛选">
            <button
              v-for="option in scopeOptions"
              :key="option.value"
              :class="{ active: ruleScopeFilter === option.value }"
              type="button"
              role="radio"
              :aria-checked="ruleScopeFilter === option.value"
              @click="ruleScopeFilter = option.value"
            >
              {{ option.label }}
            </button>
          </div>
          <label class="rule-filter-select">
            合同类型
            <select v-model="ruleContractTypeFilter">
              <option v-for="option in contractTypeOptions" :key="option.value" :value="option.value">
                {{ option.label }}
              </option>
            </select>
          </label>
          <button
            v-for="rule in filteredRules"
            :key="rule.id"
            :class="['rule-row', { active: selectedRule?.id === rule.id, disabled: !rule.enabled }]"
            type="button"
            @click="selectedRuleId = rule.id"
          >
            <span>{{ rule.id }} / {{ languageText(ruleLanguage(rule)) }} / {{ ruleScopeText(rule) }}</span>
            <strong>{{ rule.name }}</strong>
            <small>{{ categoryText(rule.type) }} / {{ contractTypeSummary(rule) }} / {{ riskText(rule.risk_level) }}</small>
          </button>
          <section v-if="!filteredRules.length" class="empty-results">当前筛选条件下暂无规则。</section>
        </div>

        <div v-if="selectedRule" class="rule-editor">
          <div class="rule-editor-head">
            <div>
              <strong>{{ selectedRule.name }}</strong>
              <small>{{ selectedRule.id }}</small>
            </div>
            <label class="switch-line">
              <input type="checkbox" :checked="selectedRule.enabled" @change="toggleSelectedRule" />
              <span>{{ selectedRule.enabled ? "已启用" : "已停用" }}</span>
            </label>
          </div>

          <label>
            风险等级
            <select :value="selectedRule.risk_level" @change="updateSelectedRule({ risk_level: inputValue($event) })">
              <option value="high">高危</option>
              <option value="medium">中危</option>
              <option value="low">低危</option>
              <option value="info">提示</option>
            </select>
          </label>
          <label>
            修改建议
            <textarea :value="selectedRule.suggestion" rows="4" @change="updateSelectedRule({ suggestion: inputValue($event) })"></textarea>
          </label>
          <label>
            适用合同类型
            <textarea
              :value="contractTypeText(selectedRule)"
              rows="2"
              placeholder="留空表示全部合同；每行一个类型码"
              @change="updateSelectedContractTypes"
            ></textarea>
          </label>
          <label>
            规则模式 / 关键词
            <textarea :value="patternText(selectedRule)" rows="5" @change="updateSelectedPatterns"></textarea>
          </label>
          <small class="reference">当前编辑为运行时配置，不会直接写回 YAML 文件。</small>
        </div>
      </div>

      <div class="rule-test-panel">
        <label>
          测试文本
          <textarea v-model="ruleTestText" rows="5" placeholder="粘贴一段合同条款，测试当前规则库会命中哪些发现。"></textarea>
        </label>
        <div class="inline-actions">
          <button class="primary-button" type="button" :disabled="!ruleTestText.trim()" @click="runRuleTest">测试规则</button>
          <span class="model-note">{{ ruleTestResults.length }} 条命中</span>
        </div>
        <div class="test-result-list">
          <article v-for="finding in ruleTestResults" :key="finding.id" class="test-result-card">
            <strong>{{ finding.title }}</strong>
            <small>{{ riskText(finding.risk_level) }} / {{ finding.evidence.rule_id }}</small>
            <p>{{ finding.detail }}</p>
          </article>
        </div>
      </div>

      <div class="rule-test-panel">
        <div class="rule-editor-head">
          <div>
            <strong>规则版本</strong>
            <small>保存当前运行时配置，必要时回滚。</small>
          </div>
          <button class="text-button" type="button" @click="loadRuleVersions">刷新版本</button>
        </div>
        <div class="test-result-list">
          <article v-for="version in ruleVersions" :key="version.version_id" class="test-result-card">
            <strong>{{ version.version_id }}</strong>
            <small>{{ version.rule_count }} 条规则 / {{ formatDate(version.created_at) }}</small>
            <p>{{ version.message }}</p>
            <button class="ghost-button" type="button" @click="rollbackRuleVersion(version.version_id)">回滚到此版本</button>
          </article>
          <section v-if="!ruleVersions.length" class="empty-results">暂无已保存版本。</section>
        </div>
      </div>
    </section>

    <section v-if="activeSection === 'evaluation'" class="subsection-panel">
      <div class="panel-head compact">
        <div>
          <h4>评估仪表盘</h4>
          <p>持续观察样本集召回、漏报、违规命中和 CUAD 数据接入状态。</p>
        </div>
        <button class="outline-icon-button" type="button" @click="loadEvaluation">刷新</button>
      </div>

      <div v-if="evaluation" class="evaluation-grid">
        <article class="mini-metric">
          <span>平均召回率</span>
          <strong>{{ formatPercent(evaluation.average_recall) }}</strong>
          <small>{{ evaluation.passed }} / {{ evaluation.cases }} 个样本通过</small>
        </article>
        <article class="mini-metric">
          <span>漏报</span>
          <strong>{{ evaluation.missed }}</strong>
          <small>期望命中但未命中</small>
        </article>
        <article class="mini-metric">
          <span>违规命中</span>
          <strong>{{ evaluation.violations }}</strong>
          <small>不应命中的规则</small>
        </article>
        <article class="mini-metric">
          <span>CUAD</span>
          <strong>{{ evaluation.cuad_available ? evaluation.cuad_documents : "未接入" }}</strong>
          <small>{{ evaluation.cuad_available ? `${evaluation.cuad_qas} 问题 / ${evaluation.cuad_answers} 答案` : "运行 scripts/download_cuad.py 后可用" }}</small>
        </article>
      </div>

      <details class="fold-panel">
        <summary>评估趋势与用例明细</summary>
        <div v-if="evaluation?.trend.length" class="eval-case-list">
          <article v-for="run in evaluation.trend" :key="run.created_at" class="eval-case-card">
            <div>
              <strong>{{ formatDate(run.created_at) }}</strong>
              <span :class="['status-pill', run.failed ? 'failed' : 'succeeded']">{{ run.failed ? "存在失败" : "全部通过" }}</span>
            </div>
            <meter min="0" max="1" :value="run.average_recall"></meter>
            <small>
              {{ run.cases }} 样本 / recall {{ formatPercent(run.average_recall) }} / 漏报 {{ run.missed }} / 违规 {{ run.violations }}
            </small>
          </article>
        </div>
        <section v-else class="empty-results">暂无趋势记录。</section>

        <div v-if="evaluation" class="eval-case-list">
          <article v-for="item in evaluation.results" :key="item.file" class="eval-case-card">
            <div>
              <strong>{{ item.file }}</strong>
              <span :class="['status-pill', item.passed ? 'succeeded' : 'failed']">{{ item.passed ? "通过" : "失败" }}</span>
            </div>
            <meter min="0" max="1" :value="item.recall"></meter>
            <small>
              recall {{ formatPercent(item.recall) }} / 漏报 {{ item.missed.length }} / 违规 {{ item.violations.length }} / 未标注命中 {{ item.unexpected.length }}
            </small>
          </article>
        </div>
      </details>
    </section>

    <details v-if="activeSection === 'evaluation'" class="subsection-panel fold-section">
      <summary>真实样本验证</summary>
      <div class="panel-head compact">
        <div>
          <h4>真实样本验证</h4>
          <p>登记脱敏后的真实合同片段，持续验证规则在真实场景里的稳定性。</p>
        </div>
        <button class="outline-icon-button" type="button" @click="loadRealSamples">刷新</button>
      </div>

      <div class="real-sample-grid">
        <div class="rule-test-panel">
          <label>
            样本名称
            <input v-model="realSampleName" placeholder="例如：技术服务合同 / 付款条款" />
          </label>
          <label>
            合同文本
            <textarea v-model="realSampleText" rows="6" placeholder="粘贴真实合同片段，后端会脱敏后保存。"></textarea>
          </label>
          <div class="rule-pick-panel">
            <div>
              <strong>期望命中规则</strong>
              <small>选择中文或英文规则名称，系统会自动提交内部规则 ID。</small>
            </div>
            <div class="rule-language-filter" role="radiogroup" aria-label="期望规则语言筛选">
              <button
                v-for="option in languageOptions"
                :key="option.value"
                :class="{ active: expectedRuleLanguageFilter === option.value }"
                type="button"
                role="radio"
                :aria-checked="expectedRuleLanguageFilter === option.value"
                @click="expectedRuleLanguageFilter = option.value"
              >
                {{ option.label }}
              </button>
            </div>
            <div class="rule-pick-list">
              <label v-for="rule in filteredExpectedRules" :key="rule.id" class="rule-pick-item">
                <input
                  type="checkbox"
                  :checked="realSampleExpectedIds.includes(rule.id)"
                  @change="toggleExpectedRule(rule.id, ($event.target as HTMLInputElement).checked)"
                />
                <span>
                  <strong>{{ rule.name }}</strong>
                  <small>{{ riskText(rule.risk_level) }} / {{ rule.id }}</small>
                </span>
              </label>
            </div>
          </div>
          <button class="primary-button" type="button" :disabled="!realSampleText.trim()" @click="createRealSample">
            登记样本
          </button>
        </div>

        <div class="rule-test-panel">
          <div class="evaluation-grid compact-metrics">
            <article class="mini-metric">
              <span>真实样本</span>
              <strong>{{ realSamples.length }}</strong>
              <small>已脱敏登记</small>
            </article>
            <article class="mini-metric">
              <span>真实样本召回</span>
              <strong>{{ realSampleSummary ? formatPercent(realSampleSummary.average_recall) : "-" }}</strong>
              <small>{{ realSampleSummary?.passed ?? 0 }} / {{ realSampleSummary?.cases ?? 0 }} 通过</small>
            </article>
          </div>
          <div class="test-result-list">
            <article v-for="sample in realSamples" :key="sample.sample_id" class="test-result-card">
              <strong>{{ sample.name }}</strong>
              <small>{{ sample.source_label }} / {{ formatDate(sample.created_at) }}</small>
              <p>{{ sample.redacted_text.slice(0, 140) }}{{ sample.redacted_text.length > 140 ? "..." : "" }}</p>
            </article>
            <section v-if="!realSamples.length" class="empty-results">暂无真实样本。</section>
          </div>
        </div>
      </div>
    </details>

    <details v-if="activeSection === 'evaluation'" class="subsection-panel fold-section">
      <summary>人工反馈沉淀</summary>
      <div class="panel-head compact">
        <div>
          <h4>人工反馈沉淀</h4>
          <p>把修改和忽略结果转成规则与 Span 后续优化依据。</p>
        </div>
        <button class="outline-icon-button" type="button" @click="loadFeedbackSummary">刷新</button>
      </div>

      <div v-if="feedbackSummary" class="evaluation-grid">
        <article class="mini-metric">
          <span>发现项</span>
          <strong>{{ feedbackSummary.findings }}</strong>
          <small>{{ feedbackSummary.reports }} 份报告</small>
        </article>
        <article class="mini-metric">
          <span>修改 / 忽略</span>
          <strong>{{ feedbackSummary.confirmed }} / {{ feedbackSummary.dismissed }}</strong>
          <small>人工复核结果</small>
        </article>
        <article class="mini-metric">
          <span>Span 反馈</span>
          <strong>{{ feedbackSummary.span_confirmed }} / {{ feedbackSummary.span_dismissed }}</strong>
          <small>修改 / 忽略</small>
        </article>
        <article class="mini-metric">
          <span>Span 平均置信度</span>
          <strong>{{ formatPercent(feedbackSummary.span_average_confidence) }}</strong>
          <small>{{ feedbackSummary.span_findings }} 条 Span 发现</small>
        </article>
      </div>
      <div v-if="ruleImprovements.length" class="test-result-list">
        <article v-for="item in ruleImprovements.slice(0, 5)" :key="item.rule_id" class="test-result-card">
          <strong>{{ item.title }}</strong>
          <small>{{ item.rule_id }} / 确认 {{ item.confirmed }} / 忽略 {{ item.dismissed }} / 已处理 {{ item.resolved }}</small>
          <p>{{ item.recommendation }}</p>
        </article>
      </div>
    </details>

    <details v-if="activeSection === 'evaluation'" class="subsection-panel fold-section">
      <summary>覆盖矩阵</summary>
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
          <span role="columnheader">优先级</span>
          <span role="columnheader">下一步</span>
        </div>
        <div v-for="row in coverageRows" :key="row.topic" class="coverage-row" role="row">
          <strong role="cell">{{ row.topic }}</strong>
          <span role="cell">{{ row.source }}</span>
          <span role="cell"><mark :class="row.levelClass">{{ row.level }}</mark></span>
          <span role="cell"><mark :class="row.priorityClass">{{ row.priority }}</mark></span>
          <span role="cell">{{ row.next }}</span>
        </div>
      </div>
    </details>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ApiClient } from "../api";
import type {
  EvaluationSummary,
  FeedbackSummary,
  Finding,
  HealthResponse,
  RealSample,
  ReviewModelMode,
  RuleImprovementItem,
  RuleItem,
  RuleVersion,
} from "../types";

const props = defineProps<{
  selectedModel: ReviewModelMode;
  apiBase: string;
  apiKey: string;
  health: HealthResponse | null;
  activeSection: "library" | "span" | "evaluation";
}>();

const emit = defineEmits<{
  "update:selectedModel": [value: ReviewModelMode];
}>();

const spanProvider = computed(() => props.health?.span_extraction_provider?.toLowerCase() ?? "unknown");
const spanModelName = computed(() => props.health?.span_extraction_local_model || "未配置");
const spanAvailable = computed(() => Boolean(props.health?.span_extraction_available));
const spanRuntimeLabel = computed(() => {
  if (!props.health) return "待检测";
  if (!spanAvailable.value) return "不可用";
  return spanProvider.value === "local" ? "本地模型" : "API 模型";
});

const spanChoiceText = computed(() =>
  spanAvailable.value
    ? `当前选择 Span 抽取模型：审查时会使用${spanRuntimeLabel.value}定位证据片段，并写入报告 trace。`
    : "当前选择 Span 抽取模型：后端尚未提供可用的 Span 抽取能力，请先检查服务配置。",
);

const rules = ref<RuleItem[]>([]);
const selectedRuleId = ref<string | null>(null);
const ruleLanguageFilter = ref<"all" | "zh" | "en" | "mixed">("all");
const ruleScopeFilter = ref<"all" | "general" | "dedicated">("all");
const ruleContractTypeFilter = ref("all");
const expectedRuleLanguageFilter = ref<"all" | "zh" | "en" | "mixed">("all");
const ruleTestText = ref("");
const ruleTestResults = ref<Finding[]>([]);
const evaluation = ref<EvaluationSummary | null>(null);
const realSampleSummary = ref<EvaluationSummary | null>(null);
const feedbackSummary = ref<FeedbackSummary | null>(null);
const ruleImprovements = ref<RuleImprovementItem[]>([]);
const realSamples = ref<RealSample[]>([]);
const realSampleName = ref("");
const realSampleText = ref("");
const realSampleExpectedIds = ref<string[]>([]);
const ruleVersions = ref<RuleVersion[]>([]);
const rulesClient = computed(() => new ApiClient(props.apiBase, props.apiKey));
const filteredRules = computed(() =>
  rules.value.filter((rule) =>
    (ruleLanguageFilter.value === "all" || ruleLanguage(rule) === ruleLanguageFilter.value)
    && (ruleScopeFilter.value === "all" || ruleScope(rule) === ruleScopeFilter.value)
    && (
      ruleContractTypeFilter.value === "all"
      || rule.contract_types?.includes(ruleContractTypeFilter.value)
      || (ruleContractTypeFilter.value === "general_commercial" && ruleScope(rule) === "general")
    ),
  ),
);
const filteredExpectedRules = computed(() =>
  rules.value.filter((rule) =>
    expectedRuleLanguageFilter.value === "all" || ruleLanguage(rule) === expectedRuleLanguageFilter.value,
  ),
);
const selectedRule = computed(() =>
  filteredRules.value.find((rule) => rule.id === selectedRuleId.value) ?? filteredRules.value[0] ?? null,
);
const sectionTitle = computed(() => {
  if (props.activeSection === "library") return "规则库管理";
  if (props.activeSection === "evaluation") return "评估仪表盘";
  return "Span 抽取模型";
});
const sectionDescription = computed(() => {
  if (props.activeSection === "library") return "按语言、合同类型和通用/专属范围管理当前运行时规则库。";
  if (props.activeSection === "evaluation") return "持续观察样本集召回、漏报、违规命中和 CUAD 数据接入状态。";
  return "选择审查模型并查看 Span 抽取 provider、本地模型和默认执行状态。";
});

function selectModel(value: ReviewModelMode) {
  emit("update:selectedModel", value);
  localStorage.setItem("contract-agent-review-model", value);
}

async function loadRules() {
  rules.value = await rulesClient.value.listRules();
  if (!selectedRuleId.value && filteredRules.value.length) {
    selectedRuleId.value = filteredRules.value[0].id;
  }
  await loadRuleVersions();
}

async function updateSelectedRule(patch: Partial<RuleItem>) {
  if (!selectedRule.value) return;
  const updated = await rulesClient.value.updateRule(selectedRule.value.id, patch);
  rules.value = rules.value.map((rule) => (rule.id === updated.id ? updated : rule));
}

async function toggleSelectedRule(event: Event) {
  await updateSelectedRule({ enabled: (event.target as HTMLInputElement).checked });
}

function inputValue(event: Event): string {
  return (event.target as HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement).value;
}

function patternText(rule: RuleItem): string {
  return rule.type === "presence" ? rule.keywords.join("\n") : rule.any_of.join("\n");
}

function contractTypeText(rule: RuleItem): string {
  return (rule.contract_types ?? []).join("\n");
}

function ruleScope(rule: RuleItem): "general" | "dedicated" {
  return rule.contract_types?.length ? "dedicated" : "general";
}

function ruleScopeText(rule: RuleItem): string {
  return ruleScope(rule) === "general" ? "通用" : "专属";
}

function contractTypeSummary(rule: RuleItem): string {
  const types = rule.contract_types ?? [];
  if (!types.length) return "全部合同";
  return types.map(contractTypeLabel).join("、");
}

function contractTypeLabel(value: string): string {
  return contractTypeOptions.find((item) => item.value === value)?.label ?? value;
}

async function updateSelectedPatterns(event: Event) {
  if (!selectedRule.value) return;
  const values = inputValue(event)
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (selectedRule.value.type === "presence") {
    await updateSelectedRule({ keywords: values });
  } else {
    await updateSelectedRule({ any_of: values });
  }
}

async function updateSelectedContractTypes(event: Event) {
  const values = inputValue(event)
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  await updateSelectedRule({ contract_types: values });
}

async function runRuleTest() {
  ruleTestResults.value = await rulesClient.value.testRules(ruleTestText.value);
}

async function saveRuleVersion() {
  const message = `前端保存: ${new Date().toLocaleString()}`;
  await rulesClient.value.saveRuleVersion(message);
  await loadRuleVersions();
}

async function loadRuleVersions() {
  ruleVersions.value = await rulesClient.value.listRuleVersions();
}

async function rollbackRuleVersion(versionId: string) {
  await rulesClient.value.rollbackRuleVersion(versionId);
  await loadRules();
}

function riskText(value: string): string {
  return { high: "高危", medium: "中危", low: "低危", info: "提示" }[value] ?? value;
}

function ruleLanguage(rule: RuleItem): "zh" | "en" | "mixed" {
  const text = [
    rule.name,
    rule.reference,
    rule.suggestion,
    rule.capture_hint,
    ...rule.keywords,
    ...rule.any_of,
  ].join(" ");
  const hasZh = /[\u4e00-\u9fff]/.test(text);
  const hasEn = /[A-Za-z]/.test(text);
  if (hasZh && hasEn) return "mixed";
  if (hasEn) return "en";
  return "zh";
}

function languageText(value: "zh" | "en" | "mixed"): string {
  return { zh: "中文", en: "英文", mixed: "中英" }[value];
}

function categoryText(value: string): string {
  return { presence: "必备条款", pattern: "风险模式" }[value] ?? value;
}

async function loadEvaluation() {
  evaluation.value = await rulesClient.value.evaluationSummary();
  await loadRealSamples();
  await loadFeedbackSummary();
}

async function loadRealSamples() {
  realSamples.value = await rulesClient.value.listRealSamples();
  realSampleSummary.value = await rulesClient.value.realSamplesSummary();
}

async function createRealSample() {
  await rulesClient.value.createRealSample({
    name: realSampleName.value,
    text: realSampleText.value,
    expected_rule_ids: realSampleExpectedIds.value,
    must_not_hit: [],
    source_label: "real_contract",
  });
  realSampleName.value = "";
  realSampleText.value = "";
  realSampleExpectedIds.value = [];
  await loadRealSamples();
}

async function loadFeedbackSummary() {
  feedbackSummary.value = await rulesClient.value.feedbackSummary();
  ruleImprovements.value = await rulesClient.value.ruleImprovements();
}

function formatPercent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

function formatDate(value: string): string {
  return new Date(value).toLocaleString();
}

function toggleExpectedRule(ruleId: string, checked: boolean) {
  if (checked && !realSampleExpectedIds.value.includes(ruleId)) {
    realSampleExpectedIds.value = [...realSampleExpectedIds.value, ruleId];
  } else if (!checked) {
    realSampleExpectedIds.value = realSampleExpectedIds.value.filter((id) => id !== ruleId);
  }
}

onMounted(() => {
  void loadRules();
  void loadEvaluation();
});

watch([ruleLanguageFilter, ruleScopeFilter, ruleContractTypeFilter], () => {
  if (!selectedRule.value && filteredRules.value.length) {
    selectedRuleId.value = filteredRules.value[0].id;
  }
});

const metrics = computed(() => [
  { label: "规则文件", value: "3", note: "presence / patterns / CUAD" },
  { label: "样本集", value: "CUAD", note: "原文抽样与问答标注" },
  { label: "证据链", value: spanRuntimeLabel.value, note: "条款定位与引用复核" },
]);

const runtimeItems = computed(() => [
  {
    label: "Span provider",
    value: spanProvider.value,
    note: props.health ? "来自后端 /health" : "等待连接后端",
  },
  {
    label: "本地模型",
    value: spanProvider.value === "local" ? spanModelName.value : "未启用",
    note: spanProvider.value === "local" ? "离线缓存优先加载" : "当前 provider 不使用本地模型",
  },
  {
    label: "默认执行",
    value: props.health?.span_extraction_default_enabled ? "已启用" : "未启用",
    note: "上传审查时仍可在前端切换",
  },
]);

const languageOptions: Array<{ label: string; value: "all" | "zh" | "en" | "mixed" }> = [
  { label: "全部", value: "all" },
  { label: "中文", value: "zh" },
  { label: "英文", value: "en" },
  { label: "中英", value: "mixed" },
];

const scopeOptions: Array<{ label: string; value: "all" | "general" | "dedicated" }> = [
  { label: "全部", value: "all" },
  { label: "通用", value: "general" },
  { label: "专属", value: "dedicated" },
];

const contractTypeOptions: Array<{ label: string; value: string }> = [
  { label: "全部合同", value: "all" },
  { label: "通用商务合同", value: "general_commercial" },
  { label: "技术服务合同", value: "technical_service" },
  { label: "数据处理合同", value: "data_processing" },
  { label: "租赁合同", value: "lease" },
  { label: "劳动合同", value: "labor" },
  { label: "买卖合同", value: "sales" },
  { label: "采购合同", value: "purchase" },
  { label: "借款合同", value: "loan" },
  { label: "担保合同", value: "guarantee" },
  { label: "保密协议", value: "nda" },
  { label: "许可合同", value: "license" },
  { label: "物业服务合同", value: "property_service" },
  { label: "外包服务合同", value: "outsourcing" },
  { label: "渠道合作合同", value: "channel" },
  { label: "结算分成合同", value: "settlement" },
  { label: "物流运输合同", value: "logistics" },
  { label: "施工建设合同", value: "construction" },
];

const modules = computed(() => [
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
    status: spanAvailable.value ? spanRuntimeLabel.value : "不可用",
    statusClass: spanAvailable.value ? "succeeded" : "queued",
    active: spanAvailable.value,
    recommended: true,
    recommendation: "说明：它能直接定位风险条款原文，减少只靠正则带来的漏报和证据不准。",
    description: spanProvider.value === "local"
      ? `当前接入 ${spanModelName.value}，用于抽取合同条款证据范围。`
      : "抽取条款证据范围，补足规则无法覆盖的语义风险。",
    items: [
      spanProvider.value === "local" ? "本地 CUDA / CPU 自动选择" : "按 provider 调用抽取服务",
      "输出 answer_start / text",
      "与人工复核结果对齐",
    ],
  },
  {
    title: "CUAD 评估",
    status: "可运行",
    statusClass: "succeeded",
    active: false,
    description: "对真实合同样本做命中率、误报、漏报复盘。",
    items: ["按问题类别评估召回", "抽样扩充正则", "记录漏报主题"],
  },
]);

const coverageRows = [
  {
    topic: "付款与最低承诺",
    source: "patterns + CUAD",
    level: "较高",
    levelClass: "good",
    priority: "P2",
    priorityClass: "warn",
    next: "用真实样本补充账期、最低消费、阶梯价表达。",
  },
  {
    topic: "终止、转让、控制权变更",
    source: "patterns + Span",
    level: "较高",
    levelClass: "good",
    priority: "P1",
    priorityClass: "risk",
    next: "已补转让限制和控制权变更规则，继续用真实样本校准。",
  },
  {
    topic: "知识产权许可",
    source: "patterns + CUAD",
    level: "较高",
    levelClass: "good",
    priority: "P1",
    priorityClass: "risk",
    next: "已补许可范围、反向许可、开源限制，继续补行业表达。",
  },
  {
    topic: "责任上限与赔偿",
    source: "patterns + presence",
    level: "较高",
    levelClass: "good",
    priority: "P2",
    priorityClass: "warn",
    next: "拆分间接损失、惩罚性赔偿、保密/IP 例外责任。",
  },
  {
    topic: "保险、审计、第三方受益",
    source: "presence + patterns + CUAD",
    level: "中等",
    levelClass: "warn",
    priority: "P0",
    priorityClass: "risk",
    next: "已补保险、审计 presence 和第三方受益 pattern，继续用真实样本验证误报。",
  },
];
</script>



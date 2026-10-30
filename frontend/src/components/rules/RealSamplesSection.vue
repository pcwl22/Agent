<template>
  <section class="subsection-panel">
    <div class="panel-head compact">
      <div>
        <h4>真实样本验证</h4>
        <p>登记脱敏后的真实合同片段，持续验证规则在真实场景里的稳定性。</p>
      </div>
      <button class="outline-icon-button" type="button" @click="emit('refresh')">刷新</button>
    </div>
    <section v-if="error" class="notice error" role="alert">{{ error }}</section>

    <div :class="['real-sample-grid', { 'read-only': !canWrite }]">
      <div v-if="canWrite" class="rule-test-panel">
        <div class="rule-editor-head">
          <div>
            <strong>{{ editingId ? "编辑真实样本" : "登记真实样本" }}</strong>
            <small>{{ editingId ? "保存后会重新脱敏并刷新验证结果。" : "新增样本会写入真实样本集。" }}</small>
          </div>
          <button
            v-if="editingId"
            class="text-button"
            type="button"
            @click="emit('reset')"
          >
            取消编辑
          </button>
        </div>
        <label>
          样本名称
          <input
            :value="name"
            placeholder="例如：技术服务合同 / 付款条款"
            @input="emit('update:name', inputValue($event))"
          />
        </label>
        <label>
          合同文本
          <textarea
            :value="text"
            rows="6"
            placeholder="粘贴真实合同片段，后端会脱敏后保存。"
            @input="emit('update:text', inputValue($event))"
          ></textarea>
        </label>
        <section class="review-perspective-panel" aria-label="样本审查视角">
          <div>
            <strong>样本审查视角</strong>
            <small>该视角会同时作用于规则匹配和迭代质量门禁。</small>
          </div>
          <div class="segmented-control" role="radiogroup">
            <button
              v-for="option in perspectiveOptions"
              :key="option.value"
              type="button"
              role="radio"
              :class="{ active: perspective === option.value }"
              :aria-checked="perspective === option.value"
              @click="emit('update:perspective', option.value)"
            >
              {{ option.label }}
            </button>
          </div>
        </section>
        <label class="rule-picker-search">
          <span>搜索规则</span>
          <input
            :value="query"
            type="search"
            aria-label="搜索规则"
            placeholder="按规则名称、标识或依据搜索"
            @input="emit('update:query', inputValue($event))"
          />
          <small>显示 {{ filteredExpectedRules.length }} / {{ ruleCount }} 条规则</small>
        </label>
        <details
          class="rule-pick-panel"
          :open="expectedOpen"
          @toggle="emit('update:expected-open', detailsOpen($event))"
        >
          <summary>
            <span>
              <strong>期望命中规则</strong>
              <small>选择应命中的规则标识，用于验证召回。</small>
            </span>
            <span class="rule-pick-count">已选 {{ expectedRuleIds.length }}</span>
          </summary>
          <div v-if="filteredExpectedRules.length" class="rule-pick-list">
            <label v-for="rule in filteredExpectedRules" :key="rule.id" class="rule-pick-item">
              <input
                type="checkbox"
                :checked="expectedRuleIds.includes(rule.id)"
                @change="emit('toggle-expected', rule.id, checked($event))"
              />
              <span>
                <strong>{{ ruleDisplayName(rule) }}</strong>
                <small>{{ expectedRuleMeta(rule) }}</small>
              </span>
            </label>
          </div>
          <p v-else class="rule-pick-empty">没有匹配的规则。</p>
        </details>
        <details
          class="rule-pick-panel"
          :open="mustNotOpen"
          @toggle="emit('update:must-not-open', detailsOpen($event))"
        >
          <summary>
            <span>
              <strong>不应命中规则</strong>
              <small>选择真实样本中不该触发的规则，用于压制误报。</small>
            </span>
            <span class="rule-pick-count">已选 {{ mustNotHitIds.length }}</span>
          </summary>
          <div v-if="filteredExpectedRules.length" class="rule-pick-list compact">
            <label v-for="rule in filteredExpectedRules" :key="`must-not-${rule.id}`" class="rule-pick-item">
              <input
                type="checkbox"
                :checked="mustNotHitIds.includes(rule.id)"
                @change="emit('toggle-must-not', rule.id, checked($event))"
              />
              <span>
                <strong>{{ ruleDisplayName(rule) }}</strong>
                <small>{{ expectedRuleMeta(rule) }}</small>
              </span>
            </label>
          </div>
          <p v-else class="rule-pick-empty">没有匹配的规则。</p>
        </details>
        <div class="inline-actions">
          <button class="primary-button" type="button" :disabled="!canWrite || !text.trim()" @click="emit('save')">
            {{ editingId ? "保存样本" : "登记样本" }}
          </button>
          <button
            v-if="editingId"
            class="ghost-button"
            type="button"
            @click="emit('reset')"
          >
            取消
          </button>
        </div>
      </div>

      <div class="rule-test-panel">
        <div class="evaluation-grid compact-metrics">
          <article class="mini-metric">
            <span>已加载样本</span>
            <strong>{{ cards.length }}</strong>
            <small>分页显示</small>
          </article>
          <article class="mini-metric">
            <span>真实样本召回</span>
            <strong>{{ summary ? formatPercent(summary.average_recall) : "-" }}</strong>
            <small>{{ summary?.passed ?? 0 }} / {{ summary?.cases ?? 0 }} 通过</small>
          </article>
        </div>
        <div class="test-result-list">
          <article v-for="item in cards" :key="item.sample.sample_id" class="test-result-card sample-result-card">
            <div class="sample-result-head">
              <strong>{{ item.sample.name }}</strong>
              <span
                v-if="item.result"
                :class="['status-pill', item.result.passed ? 'succeeded' : 'failed']"
              >
                {{ item.result.passed ? "通过" : "失败" }}
              </span>
            </div>
            <small>
              {{ item.sample.source_label }} / {{ formatDate(item.sample.created_at) }}
              / {{ perspectiveLabel(item.sample.review_perspective) }}
              <template v-if="item.result">
                / recall {{ formatPercent(item.result.recall) }}
              </template>
            </small>
            <div :class="['sample-provenance', item.provenance.verified ? 'verified' : 'unverified']">
              <strong>{{ item.provenance.label }}</strong>
              <small>
                {{ item.provenance.splitLabel }} · {{ item.provenance.schemaLabel }} ·
                内容指纹 {{ item.provenance.fingerprintCount }} 条 ·
                来源引用 {{ item.provenance.sourceRefCount }} 条
              </small>
            </div>
            <p>{{ item.sample.redacted_text.slice(0, 140) }}{{ item.sample.redacted_text.length > 140 ? "..." : "" }}</p>
            <div class="sample-rule-tags">
              <span>期望 {{ item.sample.expected_rule_ids.length }}</span>
              <span>禁止 {{ item.sample.must_not_hit.length }}</span>
              <span v-if="item.result">漏报 {{ item.result.missed.length }}</span>
              <span v-if="item.result">违规 {{ item.result.violations.length }}</span>
              <span v-if="item.result">未标注 {{ item.result.unexpected.length }}</span>
            </div>
            <div v-if="item.result && !item.result.passed" class="sample-result-detail">
              <small v-if="item.result.missed.length">漏报：{{ item.result.missed.map(ruleLabel).join("、") }}</small>
              <small v-if="item.result.violations.length">违规：{{ item.result.violations.map(ruleLabel).join("、") }}</small>
            </div>
            <div class="sample-card-actions">
              <template v-if="canWrite && pendingDeleteId === item.sample.sample_id">
                <button class="text-button danger" type="button" @click="emit('delete', item.sample.sample_id)">确认删除</button>
                <button class="text-button" type="button" @click="emit('update:pending-delete-id', null)">取消</button>
              </template>
              <template v-else>
                <button
                  v-if="canVerify(item.sample)"
                  class="text-button"
                  type="button"
                  :disabled="verifyBusyId === item.sample.sample_id"
                  @click="emit('verify', item.sample, 'validation')"
                >
                  验证为验证集
                </button>
                <button
                  v-if="canVerify(item.sample)"
                  class="text-button"
                  type="button"
                  :disabled="verifyBusyId === item.sample.sample_id"
                  @click="emit('verify', item.sample, 'holdout')"
                >
                  验证为留出集
                </button>
                <button v-if="canWrite" class="text-button" type="button" @click="emit('edit', item.sample)">编辑</button>
                <button
                  v-if="canWrite"
                  class="text-button danger"
                  type="button"
                  @click="emit('update:pending-delete-id', item.sample.sample_id)"
                >
                  删除
                </button>
              </template>
            </div>
            <small
              v-if="requiresIndependentVerifier(item.sample)"
              class="muted"
            >
              当前账号是该标签快照的标注者，需由另一名评估管理员验证。
            </small>
          </article>
          <section v-if="!cards.length" class="empty-results">暂无真实样本。</section>
          <button
            v-if="hasMore"
            class="ghost-button"
            type="button"
            :disabled="loadingMore"
            @click="emit('load-more')"
          >
            加载更多样本
          </button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import type { SampleProvenancePresentation } from "../../datasetPresentation";
import { formatDate, formatPercent } from "../../utils";
import { ruleDisplayName } from "../../ruleDisplay";
import type {
  EvaluationCaseResult,
  EvaluationSummary,
  RealSample,
  ReviewPerspective,
  RuleItem,
} from "../../types";
import { expectedRuleMeta } from "./rulePresentation";

interface RealSampleCard {
  sample: RealSample;
  provenance: SampleProvenancePresentation;
  result: EvaluationCaseResult | null;
}

defineProps<{
  canWrite: boolean;
  cards: RealSampleCard[];
  summary: EvaluationSummary | null;
  error: string;
  filteredExpectedRules: RuleItem[];
  ruleCount: number;
  expectedRuleIds: string[];
  mustNotHitIds: string[];
  name: string;
  text: string;
  perspective: ReviewPerspective;
  perspectiveOptions: Array<{ label: string; value: ReviewPerspective }>;
  query: string;
  expectedOpen: boolean;
  mustNotOpen: boolean;
  editingId: string | null;
  pendingDeleteId: string | null;
  verifyBusyId: string | null;
  canVerify: (sample: RealSample) => boolean;
  requiresIndependentVerifier: (sample: RealSample) => boolean;
  ruleLabel: (ruleId: string) => string;
  hasMore: boolean;
  loadingMore: boolean;
}>();

const emit = defineEmits<{
  refresh: [];
  save: [];
  reset: [];
  edit: [sample: RealSample];
  delete: [sampleId: string];
  verify: [sample: RealSample, split: "validation" | "holdout"];
  "load-more": [];
  "update:name": [value: string];
  "update:text": [value: string];
  "update:perspective": [value: ReviewPerspective];
  "update:query": [value: string];
  "update:expected-open": [value: boolean];
  "update:must-not-open": [value: boolean];
  "update:pending-delete-id": [value: string | null];
  "toggle-expected": [ruleId: string, checked: boolean];
  "toggle-must-not": [ruleId: string, checked: boolean];
}>();

function inputValue(event: Event): string {
  return (event.target as HTMLInputElement | HTMLTextAreaElement).value;
}

function checked(event: Event): boolean {
  return (event.target as HTMLInputElement).checked;
}

function detailsOpen(event: Event): boolean {
  return (event.currentTarget as HTMLDetailsElement).open;
}

function perspectiveLabel(value: ReviewPerspective): string {
  return { neutral: "中立", party_a: "甲方", party_b: "乙方" }[value] ?? "中立";
}
</script>

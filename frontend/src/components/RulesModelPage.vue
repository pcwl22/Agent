<!--
  Rules and model page.
  Summarizes rule coverage, evaluation, samples, and feedback modules in the workspace.
-->
<template>
  <section class="content-panel">
    <section v-if="activeSection === 'library'" class="subsection-panel">
      <div class="panel-head compact">
        <div>
          <h4>规则库管理</h4>
          <p>按通用/专属和合同类型筛选运行时规则，支持启停和编辑建议；当前规则库以中文合同规则为主。</p>
        </div>
        <div class="inline-actions">
          <button class="outline-icon-button" type="button" @click="refreshRulesFromUi">刷新</button>
          <button
            class="outline-icon-button"
            type="button"
            :disabled="!ruleAccess.canSaveVersion"
            :title="ruleAccess.canSaveVersion ? '保存当前运行时规则版本' : '当前身份没有规则版本写入权限'"
            @click="saveRuleVersion"
          >
            保存版本
          </button>
        </div>
      </div>

      <section
        class="rule-governance-banner"
        :class="{
          local: ruleAccess.localDevelopment,
          armed: ruleAccess.breakGlassArmed,
          locked: !ruleAccess.canDirectEdit,
        }"
        role="status"
      >
        <div>
          <strong>{{ ruleGovernanceTitle }}</strong>
          <p>{{ ruleGovernanceDescription }}</p>
        </div>
        <div class="inline-actions">
          <button
            v-if="ruleAccess.breakGlassAvailable && !ruleAccess.localDevelopment"
            class="ghost-button danger"
            type="button"
            :aria-pressed="breakGlassArmed"
            @click="toggleBreakGlass"
          >
            {{ breakGlassArmed ? "关闭紧急直改" : "启用紧急直改" }}
          </button>
          <button class="ghost-button" type="button" @click="$emit('navigate-rules-section', 'feedback')">
            前往人工反馈
          </button>
          <button class="ghost-button" type="button" @click="$emit('navigate-rules-section', 'candidates')">
            查看候选队列
          </button>
        </div>
      </section>

      <div class="rules-workspace">
        <div class="rule-list-panel">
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
          <div class="rule-type-classifier" aria-label="合同类型分类">
            <button
              v-for="item in contractTypeClassifications"
              :key="item.value"
              :class="{ active: ruleContractTypeFilter === item.value }"
              type="button"
              @click="ruleContractTypeFilter = item.value"
            >
              <span>{{ item.label }}</span>
              <strong>{{ item.count }} 条</strong>
            </button>
          </div>
          <button
            v-for="rule in filteredRules"
            :key="rule.id"
            :class="['rule-row', { active: selectedRule?.id === rule.id, disabled: !rule.enabled }]"
            type="button"
            @click="selectedRuleId = rule.id"
          >
            <span>{{ ruleListMeta(rule) }}</span>
            <strong>{{ ruleDisplayName(rule) }}</strong>
            <small>{{ categoryText(rule.type) }} / {{ contractTypeSummary(rule) }} / {{ riskText(rule.risk_level) }}</small>
          </button>
          <section v-if="!filteredRules.length" class="empty-results">当前筛选条件下暂无规则。</section>
        </div>

        <div v-if="selectedRule" class="rule-editor">
          <div class="rule-editor-head">
            <div>
              <strong>{{ ruleDisplayName(selectedRule) }}</strong>
              <small>{{ ruleEditorMeta(selectedRule) }}</small>
            </div>
            <label class="switch-line">
              <input
                type="checkbox"
                :checked="selectedRule.enabled"
                :disabled="!ruleAccess.canDirectEdit"
                @change="toggleSelectedRule"
              />
              <span>{{ selectedRule.enabled ? "已启用" : "已停用" }}</span>
            </label>
          </div>

          <label>
            风险等级
            <select
              :value="selectedRule.risk_level"
              :disabled="!ruleAccess.canDirectEdit"
              @change="updateSelectedRule({ risk_level: inputValue($event) })"
            >
              <option value="high">高危</option>
              <option value="medium">中危</option>
              <option value="low">低危</option>
              <option value="info">提示</option>
            </select>
          </label>
          <label>
            修改建议
            <textarea
              :value="selectedRule.suggestion"
              rows="4"
              :readonly="!ruleAccess.canDirectEdit"
              @change="updateSelectedRule({ suggestion: inputValue($event) })"
            ></textarea>
          </label>
          <label>
            适用合同类型
            <textarea
              :value="contractTypeText(selectedRule)"
              rows="2"
              :readonly="!ruleAccess.canDirectEdit"
              placeholder="留空表示全部合同；每行一个类型码"
              @change="updateSelectedContractTypes"
            ></textarea>
          </label>
          <label>
            规则模式 / 关键词
            <textarea
              :value="patternText(selectedRule)"
              rows="5"
              :readonly="!ruleAccess.canDirectEdit"
              @change="updateSelectedPatterns"
            ></textarea>
          </label>
          <small class="reference">当前编辑为运行时配置，不会直接写回 YAML 文件。</small>
          <section v-if="ruleEditError" class="notice error" role="alert">{{ ruleEditError }}</section>
          <div v-if="ruleAccess.canDirectEdit" class="rule-danger-zone">
            <div>
              <strong>删除规则</strong>
              <small>从当前运行时规则库移除此规则；保存版本后可作为新版本记录，旧版本仍可回滚。</small>
            </div>
            <template v-if="pendingDeleteRuleId === selectedRule.id">
              <button class="text-button danger" type="button" @click="deleteSelectedRule">确认删除</button>
              <button class="text-button" type="button" @click="pendingDeleteRuleId = null">取消</button>
            </template>
            <button
              v-else
              class="ghost-button danger"
              type="button"
              @click="pendingDeleteRuleId = selectedRule.id"
            >
              删除规则
            </button>
          </div>
        </div>
      </div>

      <div class="rule-test-panel">
        <div class="rule-editor-head">
          <div>
            <strong>规则版本</strong>
            <small>保存当前运行时配置，必要时回滚或删除旧版本。</small>
          </div>
          <button class="text-button" type="button" @click="refreshRuleVersionsFromUi">刷新版本</button>
        </div>
        <section v-if="ruleVersionNotice" class="notice" role="status">{{ ruleVersionNotice }}</section>
        <section v-if="ruleVersionError" class="notice error" role="alert">{{ ruleVersionError }}</section>
        <div class="test-result-list">
          <article
            v-for="(version, index) in ruleVersions"
            :key="version.version_id"
            :class="['test-result-card', 'rule-version-card', { latest: index === 0 }]"
          >
            <div class="rule-version-title">
              <strong>{{ version.version_id }}</strong>
              <span v-if="index === 0" class="status-pill succeeded">最新版本</span>
            </div>
            <small>{{ version.rule_count }} 条规则 / {{ formatDate(version.created_at) }}</small>
            <p>{{ version.message }}</p>
            <div
              v-if="index === 0 && latestVersionDiff"
              class="rule-version-diff"
              aria-label="最新规则版本差异"
            >
              <div class="rule-version-diff-head">
                <strong>与上一版本对比</strong>
                <small v-if="latestVersionDiff.base_version_id">
                  {{ latestVersionDiff.target_version_id }} ← {{ latestVersionDiff.base_version_id }}
                </small>
                <small v-else>暂无上一版本可对比</small>
              </div>
              <div class="sample-rule-tags">
                <span class="diff-added">新增 {{ latestVersionDiff.summary.added }}</span>
                <span class="diff-removed">删除 {{ latestVersionDiff.summary.removed }}</span>
                <span class="diff-modified">修改 {{ latestVersionDiff.summary.modified }}</span>
              </div>
              <div
                v-if="latestVersionDiff.added.length || latestVersionDiff.removed.length || latestVersionDiff.modified.length"
                class="rule-version-diff-list"
              >
                <span v-for="rule in latestVersionDiff.added.slice(0, 4)" :key="`add-${rule.rule_id}`" class="diff-added">
                  新增 {{ rule.name }}
                </span>
                <span v-for="rule in latestVersionDiff.removed.slice(0, 4)" :key="`remove-${rule.rule_id}`" class="diff-removed">
                  删除 {{ rule.name }}
                </span>
                <span v-for="rule in latestVersionDiff.modified.slice(0, 4)" :key="`modify-${rule.rule_id}`" class="diff-modified">
                  修改 {{ rule.name }}：{{ rule.fields.map(ruleFieldText).join("、") }}
                </span>
              </div>
              <small v-else class="reference">最新版本与上一版本没有规则差异。</small>
            </div>
            <div class="rule-version-actions">
              <button
                class="ghost-button"
                type="button"
                :disabled="!ruleAccess.canDirectEdit"
                :title="ruleAccess.canDirectEdit ? '紧急回滚运行时规则' : '需要启用规则 break-glass 权限'"
                @click="rollbackRuleVersion(version.version_id)"
              >
                回滚到此版本
              </button>
              <template v-if="pendingDeleteRuleVersionId === version.version_id">
                <button class="text-button danger" type="button" @click="deleteRuleVersion(version.version_id)">确认删除</button>
                <button class="text-button" type="button" @click="pendingDeleteRuleVersionId = null">取消</button>
              </template>
              <button
                v-else
                class="text-button danger"
                type="button"
                :disabled="!ruleAccess.canDirectEdit"
                @click="pendingDeleteRuleVersionId = version.version_id"
              >
                删除
              </button>
            </div>
          </article>
          <section v-if="!ruleVersions.length" class="empty-results">暂无已保存版本。</section>
          <button
            v-if="ruleVersionsHasMore"
            class="ghost-button"
            type="button"
            :disabled="ruleVersionsRequest.loadingMore"
            @click="loadMoreRuleVersionsFromUi"
          >
            加载更多版本
          </button>
        </div>
      </div>
    </section>

    <RuleTestPage
      v-if="activeSection === 'test'"
      :contract-types="contractTypes"
      :rules="rules"
      @refresh-rules="refreshRulesFromUi"
    />

    <RuleCandidatesSection
      v-if="activeSection === 'candidates'"
      :candidates="ruleCandidates"
      :notice="candidateNotice"
      :error="candidateError"
      :busy-id="candidateBusyId"
      :can-write="evaluationCanWrite"
      :can-evaluate="ruleAccess.canEvaluateCandidate"
      :has-more="ruleCandidatesHasMore"
      :loading-more="ruleCandidatesRequest.loadingMore"
      @refresh="refreshRuleCandidatesFromUi"
      @load-more="loadMoreRuleCandidatesFromUi"
      @open-iteration="guideCandidateToIteration"
      @reject="rejectCandidate"
    />

    <EvaluationDashboardSection
      v-if="activeSection === 'evaluation'"
      :evaluation="evaluation"
      :refreshing="evaluationRefreshing"
      :notice="evaluationNotice"
      :error="evaluationError"
      :can-write="evaluationCanWrite"
      @refresh="loadEvaluation"
      @reset="resetEvaluationDashboard"
    />

    <section v-if="activeSection === 'real-samples'" class="subsection-panel">
      <div class="panel-head compact">
        <div>
          <h4>真实样本验证</h4>
          <p>登记脱敏后的真实合同片段，持续验证规则在真实场景里的稳定性。</p>
        </div>
        <button class="outline-icon-button" type="button" @click="refreshRealSamplesFromUi">刷新</button>
      </div>
      <section v-if="realSampleError" class="notice error" role="alert">{{ realSampleError }}</section>

      <div :class="['real-sample-grid', { 'read-only': !evaluationCanWrite }]">
        <div v-if="evaluationCanWrite" class="rule-test-panel">
          <div class="rule-editor-head">
            <div>
              <strong>{{ editingRealSampleId ? "编辑真实样本" : "登记真实样本" }}</strong>
              <small>{{ editingRealSampleId ? "保存后会重新脱敏并刷新验证结果。" : "新增样本会写入真实样本集。" }}</small>
            </div>
            <button
              v-if="editingRealSampleId"
              class="text-button"
              type="button"
              @click="resetRealSampleForm"
            >
              取消编辑
            </button>
          </div>
          <label>
            样本名称
            <input v-model="realSampleName" placeholder="例如：技术服务合同 / 付款条款" />
          </label>
          <label>
            合同文本
            <textarea v-model="realSampleText" rows="6" placeholder="粘贴真实合同片段，后端会脱敏后保存。"></textarea>
          </label>
          <section class="review-perspective-panel" aria-label="样本审查视角">
            <div>
              <strong>样本审查视角</strong>
              <small>该视角会同时作用于规则匹配和迭代质量门禁。</small>
            </div>
            <div class="segmented-control" role="radiogroup">
              <button
                v-for="option in samplePerspectiveOptions"
                :key="option.value"
                type="button"
                role="radio"
                :class="{ active: realSamplePerspective === option.value }"
                :aria-checked="realSamplePerspective === option.value"
                @click="realSamplePerspective = option.value"
              >
                {{ option.label }}
              </button>
            </div>
          </section>
          <label class="rule-picker-search">
            <span>搜索规则</span>
            <input
              v-model="realSampleRuleQuery"
              type="search"
              aria-label="搜索规则"
              placeholder="按规则名称、标识或依据搜索"
            />
            <small>显示 {{ filteredExpectedRules.length }} / {{ rules.length }} 条规则</small>
          </label>
          <details
            class="rule-pick-panel"
            :open="realSampleExpectedOpen"
            @toggle="updateExpectedRulePanel"
          >
            <summary>
              <span>
                <strong>期望命中规则</strong>
                <small>选择应命中的规则标识，用于验证召回。</small>
              </span>
              <span class="rule-pick-count">已选 {{ realSampleExpectedIds.length }}</span>
            </summary>
            <div v-if="filteredExpectedRules.length" class="rule-pick-list">
              <label v-for="rule in filteredExpectedRules" :key="rule.id" class="rule-pick-item">
                <input
                  type="checkbox"
                  :checked="realSampleExpectedIds.includes(rule.id)"
                  @change="toggleExpectedRule(rule.id, ($event.target as HTMLInputElement).checked)"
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
            :open="realSampleMustNotOpen"
            @toggle="updateMustNotRulePanel"
          >
            <summary>
              <span>
                <strong>不应命中规则</strong>
                <small>选择真实样本中不该触发的规则，用于压制误报。</small>
              </span>
              <span class="rule-pick-count">已选 {{ realSampleMustNotIds.length }}</span>
            </summary>
            <div v-if="filteredExpectedRules.length" class="rule-pick-list compact">
              <label v-for="rule in filteredExpectedRules" :key="`must-not-${rule.id}`" class="rule-pick-item">
                <input
                  type="checkbox"
                  :checked="realSampleMustNotIds.includes(rule.id)"
                  @change="toggleMustNotRule(rule.id, ($event.target as HTMLInputElement).checked)"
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
            <button class="primary-button" type="button" :disabled="!evaluationCanWrite || !realSampleText.trim()" @click="saveRealSample">
              {{ editingRealSampleId ? "保存样本" : "登记样本" }}
            </button>
            <button
              v-if="editingRealSampleId"
              class="ghost-button"
              type="button"
              @click="resetRealSampleForm"
            >
              取消
            </button>
          </div>
        </div>

        <div class="rule-test-panel">
          <div class="evaluation-grid compact-metrics">
            <article class="mini-metric">
              <span>已加载样本</span>
              <strong>{{ realSamples.length }}</strong>
              <small>分页显示</small>
            </article>
            <article class="mini-metric">
              <span>真实样本召回</span>
              <strong>{{ realSampleSummary ? formatPercent(realSampleSummary.average_recall) : "-" }}</strong>
              <small>{{ realSampleSummary?.passed ?? 0 }} / {{ realSampleSummary?.cases ?? 0 }} 通过</small>
            </article>
          </div>
          <div class="test-result-list">
            <article v-for="item in realSampleCards" :key="item.sample.sample_id" class="test-result-card sample-result-card">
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
                <small v-if="item.result.missed.length">漏报：{{ item.result.missed.map(ruleIdentifierText).join("、") }}</small>
                <small v-if="item.result.violations.length">违规：{{ item.result.violations.map(ruleIdentifierText).join("、") }}</small>
              </div>
              <div class="sample-card-actions">
                <template v-if="evaluationCanWrite && pendingDeleteRealSampleId === item.sample.sample_id">
                  <button class="text-button danger" type="button" @click="deleteRealSample(item.sample.sample_id)">确认删除</button>
                  <button class="text-button" type="button" @click="pendingDeleteRealSampleId = null">取消</button>
                </template>
                <template v-else>
                  <button
                    v-if="canVerifyRealSample(item.sample)"
                    class="text-button"
                    type="button"
                    :disabled="realSampleVerifyBusyId === item.sample.sample_id"
                    @click="verifyRealSample(item.sample, 'validation')"
                  >
                    验证为验证集
                  </button>
                  <button
                    v-if="canVerifyRealSample(item.sample)"
                    class="text-button"
                    type="button"
                    :disabled="realSampleVerifyBusyId === item.sample.sample_id"
                    @click="verifyRealSample(item.sample, 'holdout')"
                  >
                    验证为留出集
                  </button>
                  <button v-if="evaluationCanWrite" class="text-button" type="button" @click="editRealSample(item.sample)">编辑</button>
                  <button v-if="evaluationCanWrite" class="text-button danger" type="button" @click="pendingDeleteRealSampleId = item.sample.sample_id">删除</button>
                </template>
              </div>
              <small
                v-if="requiresIndependentVerifier(item.sample)"
                class="muted"
              >
                当前账号是该标签快照的标注者，需由另一名评估管理员验证。
              </small>
            </article>
            <section v-if="!realSamples.length" class="empty-results">暂无真实样本。</section>
            <button
              v-if="realSamplesHasMore"
              class="ghost-button"
              type="button"
              :disabled="realSamplesRequest.loadingMore"
              @click="loadMoreRealSamplesFromUi"
            >
              加载更多样本
            </button>
          </div>
        </div>
      </div>
    </section>

    <FeedbackSection
      v-if="activeSection === 'feedback'"
      :summary="feedbackSummary"
      :improvements="ruleImprovements"
      :notice="feedbackNotice"
      :error="feedbackError"
      :busy-id="feedbackBusyId"
      :can-write="evaluationCanWrite"
      :rule-label="ruleIdentifierText"
      @refresh="refreshFeedbackFromUi"
      @convert-sample="convertFeedbackToRealSample"
      @convert-candidate="convertFeedbackToCandidate"
    />

    <CoverageMatrixSection
      v-if="activeSection === 'coverage'"
      :rows="coverageRows"
      :refreshing="coverageRefreshing"
      :error="coverageError"
      :last-checked="coverageLastChecked"
      @refresh="refreshCoverageMatrix"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, inject, reactive, ref, watch, type ComputedRef } from "vue";
import type { ApiClient } from "../api";
import { runMutationAndRefresh, runUiTask } from "../asyncTask";
import { createOrReuseCandidateIteration } from "../candidateIteration";
import { canVerifyRealSampleLabel, realSampleProvenancePresentation } from "../datasetPresentation";
import {
  beginPageRequest,
  createPageRequestState,
  finishPageRequest,
  isLatestPageRequest,
  mergeUniqueById,
} from "../cursorPagination";
import { riskText } from "../labels";
import { filterRealSampleRules } from "../realSampleRulePicker";
import { resolveRuleAccess } from "../ruleAccess";
import {
  categoryText,
  languageText,
  ruleBelongsToContractType,
  ruleDisplayId,
  ruleDisplayName,
  ruleLanguage,
  ruleScope,
  ruleScopeText,
} from "../ruleDisplay";
import { formatDate, formatPercent } from "../utils";
import RuleTestPage from "./RuleTestPage.vue";
import CoverageMatrixSection from "./rules/CoverageMatrixSection.vue";
import EvaluationDashboardSection from "./rules/EvaluationDashboardSection.vue";
import FeedbackSection from "./rules/FeedbackSection.vue";
import RuleCandidatesSection from "./rules/RuleCandidatesSection.vue";
import type {
  AuthMeResponse,
  ContractTypeOption,
  EvaluationCaseResult,
  EvaluationSummary,
  FeedbackSummary,
  HealthResponse,
  RealSample,
  ReviewPerspective,
  RuleCandidateItem,
  RuleImprovementItem,
  RuleItem,
  RuleVersion,
  RuleVersionDiff,
} from "../types";

const props = defineProps<{
  health: HealthResponse | null;
  identity: AuthMeResponse | null;
  activeSection: "library" | "test" | "candidates" | "real-samples" | "feedback" | "coverage" | "evaluation";
  feedbackRefreshToken: number;
}>();

const emit = defineEmits<{
  "open-iteration": [iterationId: string];
  "navigate-rules-section": [section: "candidates" | "feedback"];
}>();

const rules = ref<RuleItem[]>([]);
const contractTypes = ref<ContractTypeOption[]>([{ label: "全部合同", value: "all" }]);
const selectedRuleId = ref<string | null>(null);
const pendingDeleteRuleId = ref<string | null>(null);
const ruleScopeFilter = ref<"all" | "general" | "dedicated">("all");
const ruleContractTypeFilter = ref("all");
const evaluation = ref<EvaluationSummary | null>(null);
const evaluationRefreshing = ref(false);
const evaluationNotice = ref("");
const evaluationError = ref("");
const realSampleSummary = ref<EvaluationSummary | null>(null);
const feedbackSummary = ref<FeedbackSummary | null>(null);
const ruleImprovements = ref<RuleImprovementItem[]>([]);
const ruleCandidates = ref<RuleCandidateItem[]>([]);
const ruleCandidatesHasMore = ref(false);
const ruleCandidatesCursor = ref<string | null>(null);
const ruleCandidatesRequest = reactive(createPageRequestState());
const locallyRejectedCandidateIds = new Set<string>();
const realSamples = ref<RealSample[]>([]);
const realSamplesHasMore = ref(false);
const realSamplesCursor = ref<string | null>(null);
const realSamplesRequest = reactive(createPageRequestState());
const realSampleName = ref("");
const realSampleText = ref("");
const realSamplePerspective = ref<ReviewPerspective>("neutral");
const samplePerspectiveOptions: Array<{ label: string; value: ReviewPerspective }> = [
  { label: "中立", value: "neutral" },
  { label: "甲方", value: "party_a" },
  { label: "乙方", value: "party_b" },
];

function perspectiveLabel(value: ReviewPerspective): string {
  return samplePerspectiveOptions.find((option) => option.value === value)?.label ?? "中立";
}
const realSampleExpectedIds = ref<string[]>([]);
const realSampleMustNotIds = ref<string[]>([]);
const realSampleRuleQuery = ref("");
const realSampleExpectedOpen = ref(false);
const realSampleMustNotOpen = ref(false);
const editingRealSampleId = ref<string | null>(null);
const pendingDeleteRealSampleId = ref<string | null>(null);
const realSampleVerifyBusyId = ref<string | null>(null);
const realSampleError = ref("");
const ruleEditError = ref("");
const feedbackNotice = ref("");
const feedbackError = ref("");
const feedbackBusyId = ref<string | null>(null);
const candidateNotice = ref("");
const candidateError = ref("");
const candidateBusyId = ref<string | null>(null);
const coverageRefreshing = ref(false);
const coverageError = ref("");
const coverageLastChecked = ref("");
const ruleVersionNotice = ref("");
const ruleVersionError = ref("");
const pendingDeleteRuleVersionId = ref<string | null>(null);
const breakGlassArmed = ref(false);
const ruleVersions = ref<RuleVersion[]>([]);
const ruleVersionsHasMore = ref(false);
const ruleVersionsCursor = ref<string | null>(null);
const ruleVersionsRequest = reactive(createPageRequestState());
const LIST_PAGE_SIZE = 50;
const latestVersionDiff = ref<RuleVersionDiff | null>(null);
// Shared ApiClient provided by App.vue; requests use the browser session cookie.
const rulesClient = inject("apiClient") as ComputedRef<ApiClient>;
const ruleAccess = computed(() => resolveRuleAccess(props.identity, breakGlassArmed.value));
const evaluationCanWrite = computed(() => props.identity?.capabilities.evaluation_write === true);
const ruleGovernanceTitle = computed(() => {
  if (ruleAccess.value.localDevelopment) return "本地开发模式：允许直接编辑运行时规则";
  if (ruleAccess.value.breakGlassArmed) return "紧急直改已启用";
  if (ruleAccess.value.breakGlassAvailable) return "生产规则默认只读";
  if (!props.identity) return "身份能力尚未确认，规则保持只读";
  return "当前身份只能查看生产规则";
});
const ruleGovernanceDescription = computed(() => {
  if (ruleAccess.value.localDevelopment) return "本地未启用认证，修改会直接作用于当前开发运行时。";
  if (ruleAccess.value.breakGlassArmed) return "当前操作会绕过候选评估与审批，仅用于生产事故紧急处置。";
  if (ruleAccess.value.breakGlassAvailable) return "如需事故处置，可显式启用 break-glass；常规变更应走候选迭代。";
  return "常规变更请通过人工反馈、规则候选、隔离评估和审批晋级完成。";
});
const filteredRules = computed(() =>
  rules.value.filter((rule) =>
    ruleMatchesBaseFilters(rule)
    && ruleAppliesToFilter(rule, ruleContractTypeFilter.value),
  ),
);
const filteredExpectedRules = computed(() => filterRealSampleRules(rules.value, realSampleRuleQuery.value));
const realSampleResultMap = computed(() => {
  const pairs = realSampleSummary.value?.results.map((result) => [result.file, result] as const) ?? [];
  return new Map<string, EvaluationCaseResult>(pairs);
});
const realSampleCards = computed(() =>
  realSamples.value.map((sample) => ({
    sample,
    provenance: realSampleProvenancePresentation(sample),
    result: realSampleResultMap.value.get(sample.sample_id)
      ?? realSampleResultMap.value.get(sample.name)
      ?? null,
  })),
);
const selectedRule = computed(() =>
  filteredRules.value.find((rule) => rule.id === selectedRuleId.value) ?? filteredRules.value[0] ?? null,
);

async function loadRuleList() {
  rules.value = await rulesClient.value.listRules();
  if (!selectedRuleId.value && filteredRules.value.length) {
    selectedRuleId.value = filteredRules.value[0].id;
  }
}

async function loadRules() {
  await loadRuleList();
  await loadRuleVersions();
}

async function loadContractTypes() {
  contractTypes.value = await rulesClient.value.listContractTypes();
}

async function updateSelectedRule(patch: Partial<RuleItem>) {
  if (!selectedRule.value || !ruleAccess.value.canDirectEdit) return;
  ruleEditError.value = "";
  try {
    const updated = await rulesClient.value.updateRule(selectedRule.value.id, patch);
    rules.value = rules.value.map((rule) => (rule.id === updated.id ? updated : rule));
  } catch (err) {
    ruleEditError.value = err instanceof Error ? err.message : "更新规则失败";
  }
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

function contractTypeSummary(rule: RuleItem): string {
  const types = rule.contract_types ?? [];
  if (!types.length) {
    const excludes = rule.exclude_contract_types ?? [];
    if (excludes.length) return `全部合同，排除 ${excludes.map(contractTypeLabel).join("、")}`;
    return "全部合同";
  }
  return types.map(contractTypeLabel).join("、");
}

function contractTypeLabel(value: string): string {
  return contractTypes.value.find((item) => item.value === value)?.label ?? value;
}

function ruleAppliesToFilter(rule: RuleItem, contractType: string): boolean {
  return ruleBelongsToContractType(rule, contractType);
}

function ruleMatchesBaseFilters(rule: RuleItem): boolean {
  return ruleScopeFilter.value === "all" || ruleScope(rule) === ruleScopeFilter.value;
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

async function deleteSelectedRule() {
  if (!selectedRule.value || !ruleAccess.value.canDirectEdit) return;
  const deletedId = selectedRule.value.id;
  ruleEditError.value = "";
  try {
    await rulesClient.value.deleteRule(deletedId);
    rules.value = rules.value.filter((rule) => rule.id !== deletedId);
    pendingDeleteRuleId.value = null;
    selectedRuleId.value = filteredRules.value[0]?.id ?? rules.value[0]?.id ?? null;
  } catch (err) {
    ruleEditError.value = err instanceof Error ? err.message : "删除规则失败";
  }
}

async function saveRuleVersion() {
  if (!ruleAccess.value.canSaveVersion) return;
  ruleVersionNotice.value = "";
  ruleVersionError.value = "";
  const message = `前端保存: ${new Date().toLocaleString()}`;
  try {
    const version = await rulesClient.value.saveRuleVersion(message);
    ruleVersionNotice.value = `已保存最新规则版本：${version.version_id}`;
    await loadRuleVersions();
  } catch (err) {
    ruleVersionError.value = err instanceof Error ? err.message : "保存规则版本失败";
  }
}

async function loadRuleVersions(append = false) {
  const generation = beginPageRequest(ruleVersionsRequest, append);
  if (generation === null) return;
  ruleVersionError.value = "";
  try {
    const pageRequest = rulesClient.value.listRuleVersions(
      LIST_PAGE_SIZE, append ? ruleVersionsCursor.value : null,
    );
    const [page, versionDiff] = append
      ? [await pageRequest, null]
      : await Promise.all([pageRequest, rulesClient.value.latestRuleVersionDiff()]);
    if (!isLatestPageRequest(ruleVersionsRequest, generation)) return;
    ruleVersions.value = append
      ? mergeUniqueById(ruleVersions.value, page.items, (item) => item.version_id)
      : page.items;
    ruleVersionsCursor.value = page.next_cursor ?? null;
    ruleVersionsHasMore.value = page.has_more;
    if (versionDiff) latestVersionDiff.value = versionDiff;
  } finally {
    finishPageRequest(ruleVersionsRequest, generation, append);
  }
}

async function rollbackRuleVersion(versionId: string) {
  if (!ruleAccess.value.canDirectEdit) return;
  ruleVersionNotice.value = "";
  ruleVersionError.value = "";
  try {
    await rulesClient.value.rollbackRuleVersion(versionId);
    ruleVersionNotice.value = `已回滚到规则版本：${versionId}`;
    await loadRules();
  } catch (err) {
    ruleVersionError.value = err instanceof Error ? err.message : "回滚规则版本失败";
  }
}

async function deleteRuleVersion(versionId: string) {
  if (!ruleAccess.value.canDirectEdit) return;
  ruleVersionNotice.value = "";
  ruleVersionError.value = "";
  try {
    await rulesClient.value.deleteRuleVersion(versionId);
    ruleVersionNotice.value = `已删除规则版本：${versionId}`;
    pendingDeleteRuleVersionId.value = null;
    await loadRuleVersions();
  } catch (err) {
    ruleVersionError.value = err instanceof Error ? err.message : "删除规则版本失败";
  }
}

function ruleListMeta(rule: RuleItem): string {
  const lang = ruleLanguage(rule);
  return `${ruleDisplayId(rule)} / ${languageText(lang)} / ${ruleScopeText(rule)}`;
}

function ruleEditorMeta(rule: RuleItem): string {
  return `${ruleDisplayId(rule)} / ${categoryText(rule.type)} / ${contractTypeSummary(rule)}`;
}

function expectedRuleMeta(rule: RuleItem): string {
  return `${riskText(rule.risk_level)} / ${ruleDisplayId(rule)}`;
}

function ruleIdentifierText(ruleId: string | null | undefined): string {
  const rule = rules.value.find((item) => item.id === ruleId);
  if (!rule) return ruleId || "";
  return ruleDisplayId(rule);
}

function ruleFieldText(field: string): string {
  const labels: Record<string, string> = {
    any_of: "命中模式",
    none_of: "排除模式",
    keywords: "关键词",
    suggestion: "修改建议",
    risk_level: "风险等级",
    contract_types: "适用合同类型",
    exclude_contract_types: "排除合同类型",
    enabled: "启用状态",
    name: "规则名称",
    reference: "依据",
  };
  return labels[field] ?? field;
}

async function loadEvaluation(record = true) {
  evaluationRefreshing.value = true;
  evaluationError.value = "";
  if (record) evaluationNotice.value = "";
  try {
    evaluation.value = record
      ? await rulesClient.value.createEvaluationRun()
      : await rulesClient.value.evaluationSummary();
    await loadRealSamples();
    await loadFeedbackSummary();
    if (record) evaluationNotice.value = "已记录本次评估结果。";
  } catch (err) {
    evaluationError.value = err instanceof Error ? err.message : "加载评估仪表盘失败";
  } finally {
    evaluationRefreshing.value = false;
  }
}

async function resetEvaluationDashboard() {
  if (!evaluationCanWrite.value) return;
  evaluationRefreshing.value = true;
  evaluationNotice.value = "";
  evaluationError.value = "";
  try {
    await rulesClient.value.resetEvaluationRuns();
    evaluation.value = await rulesClient.value.evaluationSummary();
    await loadRealSamples();
    await loadFeedbackSummary();
    evaluationNotice.value = "评估趋势已重置，真实样本、规则和反馈未受影响。";
  } catch (err) {
    evaluationError.value = err instanceof Error ? err.message : "重置评估趋势失败";
  } finally {
    evaluationRefreshing.value = false;
  }
}

async function loadRealSamples(append = false) {
  const generation = beginPageRequest(realSamplesRequest, append);
  if (generation === null) return;
  realSampleError.value = "";
  try {
    const pageRequest = rulesClient.value.listRealSamples(
      LIST_PAGE_SIZE, append ? realSamplesCursor.value : null,
    );
    const [page, summary] = append
      ? [await pageRequest, null]
      : await Promise.all([pageRequest, rulesClient.value.realSamplesSummary()]);
    if (!isLatestPageRequest(realSamplesRequest, generation)) return;
    realSamples.value = append
      ? mergeUniqueById(realSamples.value, page.items, (item) => item.sample_id)
      : page.items;
    realSamplesCursor.value = page.next_cursor ?? null;
    realSamplesHasMore.value = page.has_more;
    if (summary) realSampleSummary.value = summary;
  } finally {
    finishPageRequest(realSamplesRequest, generation, append);
  }
}

async function saveRealSample() {
  if (!evaluationCanWrite.value) return;
  realSampleError.value = "";
  const payload = {
    name: realSampleName.value,
    text: realSampleText.value,
    expected_rule_ids: realSampleExpectedIds.value,
    must_not_hit: realSampleMustNotIds.value,
    source_label: "real_contract",
    review_perspective: realSamplePerspective.value,
  };
  await runMutationAndRefresh(
    async () => {
      if (editingRealSampleId.value) {
        await rulesClient.value.updateRealSample(editingRealSampleId.value, payload);
      } else {
        await rulesClient.value.createRealSample(payload);
      }
    },
    resetRealSampleForm,
    loadRealSamples,
    (message) => {
      realSampleError.value = message;
    },
    "保存真实样本失败",
  );
}

function resetRealSampleForm() {
  editingRealSampleId.value = null;
  realSampleName.value = "";
  realSampleText.value = "";
  realSampleExpectedIds.value = [];
  realSampleMustNotIds.value = [];
  realSamplePerspective.value = "neutral";
  resetRealSampleRulePicker();
}

function editRealSample(sample: RealSample) {
  if (!evaluationCanWrite.value) return;
  resetRealSampleRulePicker();
  editingRealSampleId.value = sample.sample_id;
  realSampleName.value = sample.name;
  realSampleText.value = sample.redacted_text;
  realSampleExpectedIds.value = [...sample.expected_rule_ids];
  realSampleMustNotIds.value = [...sample.must_not_hit];
  realSamplePerspective.value = sample.review_perspective;
}

async function deleteRealSample(sampleId: string) {
  if (!evaluationCanWrite.value) return;
  realSampleError.value = "";
  await runMutationAndRefresh(
    () => rulesClient.value.deleteRealSample(sampleId),
    () => {
      pendingDeleteRealSampleId.value = null;
      if (editingRealSampleId.value === sampleId) {
        resetRealSampleForm();
      }
    },
    loadRealSamples,
    (message) => {
      realSampleError.value = message;
    },
    "删除真实样本失败",
  );
}

function resetRealSampleRulePicker() {
  realSampleRuleQuery.value = "";
  realSampleExpectedOpen.value = false;
  realSampleMustNotOpen.value = false;
}

function updateExpectedRulePanel(event: Event) {
  realSampleExpectedOpen.value = (event.currentTarget as HTMLDetailsElement).open;
}

function updateMustNotRulePanel(event: Event) {
  realSampleMustNotOpen.value = (event.currentTarget as HTMLDetailsElement).open;
}

function canVerifyRealSample(sample: RealSample): boolean {
  return canVerifyRealSampleLabel(
    sample,
    props.identity?.actor_id,
    props.identity?.capabilities.evaluation_verify ?? false,
  );
}

function requiresIndependentVerifier(sample: RealSample): boolean {
  return Boolean(
    props.identity?.capabilities.evaluation_verify
    && sample.label_provenance.status === "provisional"
    && sample.label_provenance.labeled_by === props.identity.actor_id,
  );
}

async function verifyRealSample(sample: RealSample, split: "validation" | "holdout") {
  realSampleError.value = "";
  realSampleVerifyBusyId.value = sample.sample_id;
  try {
    await rulesClient.value.verifyRealSample(
      sample.sample_id,
      split,
      sample.label_provenance.label_fingerprint,
      sample.review_perspective,
    );
    await loadRealSamples();
  } catch (err) {
    realSampleError.value = err instanceof Error ? err.message : "验证真实样本失败";
  } finally {
    realSampleVerifyBusyId.value = null;
  }
}

async function loadFeedbackSummary() {
  feedbackError.value = "";
  feedbackSummary.value = await rulesClient.value.feedbackSummary();
  ruleImprovements.value = await rulesClient.value.ruleImprovements();
}

async function refreshCoverageMatrix() {
  coverageError.value = "";
  coverageRefreshing.value = true;
  try {
    const [latestRules, latestRealSampleSummary, latestFeedbackSummary, latestRuleImprovements] = await Promise.all([
      rulesClient.value.listRules(),
      rulesClient.value.realSamplesSummary(),
      rulesClient.value.feedbackSummary(),
      rulesClient.value.ruleImprovements(),
    ]);
    rules.value = latestRules;
    realSampleSummary.value = latestRealSampleSummary;
    feedbackSummary.value = latestFeedbackSummary;
    ruleImprovements.value = latestRuleImprovements;
    coverageLastChecked.value = new Date().toISOString();
  } catch (err) {
    coverageError.value = err instanceof Error ? err.message : "覆盖矩阵检测失败";
  } finally {
    coverageRefreshing.value = false;
  }
}

async function loadRuleCandidates(append = false) {
  const generation = beginPageRequest(ruleCandidatesRequest, append);
  if (generation === null) return;
  candidateError.value = "";
  try {
    const page = await rulesClient.value.listRuleCandidates(
      "open",
      LIST_PAGE_SIZE,
      append ? ruleCandidatesCursor.value : null,
    );
    if (!isLatestPageRequest(ruleCandidatesRequest, generation)) return;
    const visible = page.items.filter(
      (candidate) => candidate.status === "open"
        && !locallyRejectedCandidateIds.has(candidate.candidate_id),
    );
    ruleCandidates.value = append
      ? mergeUniqueById(ruleCandidates.value, visible, (item) => item.candidate_id)
      : visible;
    ruleCandidatesCursor.value = page.next_cursor ?? null;
    ruleCandidatesHasMore.value = page.has_more;
  } finally {
    finishPageRequest(ruleCandidatesRequest, generation, append);
  }
}

function refreshRulesFromUi() {
  void runUiTask(
    loadRules,
    (message) => { ruleEditError.value = message; },
    "加载规则失败",
  );
}

function refreshRuleVersionsFromUi() {
  void runUiTask(
    loadRuleVersions,
    (message) => { ruleVersionError.value = message; },
    "加载规则版本失败",
  );
}

function loadMoreRuleVersionsFromUi() {
  void runUiTask(
    () => loadRuleVersions(true),
    (message) => { ruleVersionError.value = message; },
    "加载更多规则版本失败",
  );
}

function refreshRealSamplesFromUi() {
  void runUiTask(
    loadRealSamples,
    (message) => { realSampleError.value = message; },
    "加载真实样本失败",
  );
}

function loadMoreRealSamplesFromUi() {
  void runUiTask(
    () => loadRealSamples(true),
    (message) => { realSampleError.value = message; },
    "加载更多真实样本失败",
  );
}

function refreshFeedbackFromUi() {
  void runUiTask(
    loadFeedbackSummary,
    (message) => { feedbackError.value = message; },
    "加载人工反馈失败",
  );
}

function refreshRuleCandidatesFromUi() {
  void runUiTask(
    loadRuleCandidates,
    (message) => { candidateError.value = message; },
    "加载规则候选失败",
  );
}

function loadMoreRuleCandidatesFromUi() {
  void runUiTask(
    () => loadRuleCandidates(true),
    (message) => { candidateError.value = message; },
    "加载更多规则候选失败",
  );
}

async function guideCandidateToIteration(candidate: RuleCandidateItem) {
  if (!ruleAccess.value.canEvaluateCandidate) return;
  candidateNotice.value = "";
  candidateError.value = "";
  candidateBusyId.value = candidate.candidate_id;
  try {
    const result = await createOrReuseCandidateIteration(rulesClient.value, candidate.candidate_id);
    candidateNotice.value = result.reused
      ? `已复用候选 ${candidate.candidate_id} 的迭代，正在打开控制台。`
      : `候选 ${candidate.candidate_id} 已完成隔离评估，正在打开控制台。`;
    emit("open-iteration", result.run.iteration_id);
  } catch (err) {
    candidateError.value = err instanceof Error ? err.message : "创建候选迭代失败";
  } finally {
    candidateBusyId.value = null;
  }
}

async function rejectCandidate(candidate: RuleCandidateItem) {
  if (!evaluationCanWrite.value) return;
  candidateNotice.value = "";
  candidateError.value = "";
  candidateBusyId.value = candidate.candidate_id;
  try {
    const result = await rulesClient.value.rejectRuleCandidate(candidate.candidate_id);
    if (result.candidate.status !== "rejected") {
      throw new Error("后端未确认候选已驳回，请刷新后重试");
    }
    locallyRejectedCandidateIds.add(candidate.candidate_id);
    ruleCandidates.value = ruleCandidates.value.filter(
      (item) => item.candidate_id !== candidate.candidate_id,
    );
    candidateNotice.value = result.message;
    await loadRuleCandidates();
  } catch (err) {
    candidateError.value = err instanceof Error ? err.message : "驳回规则候选失败";
  } finally {
    candidateBusyId.value = null;
  }
}

async function convertFeedbackToRealSample(item: RuleImprovementItem) {
  if (!evaluationCanWrite.value) return;
  feedbackNotice.value = "";
  feedbackError.value = "";
  feedbackBusyId.value = item.rule_id;
  try {
    const sample = await rulesClient.value.convertRuleFeedbackToRealSample(item.rule_id);
    feedbackNotice.value = `已生成真实样本：${sample.name}`;
    await loadRealSamples();
    await loadFeedbackSummary();
  } catch (err) {
    feedbackError.value = err instanceof Error ? err.message : "转换真实样本失败";
  } finally {
    feedbackBusyId.value = null;
  }
}

async function convertFeedbackToCandidate(item: RuleImprovementItem) {
  if (!evaluationCanWrite.value) return;
  feedbackNotice.value = "";
  feedbackError.value = "";
  feedbackBusyId.value = item.rule_id;
  try {
    const candidate = await rulesClient.value.convertRuleFeedbackToCandidate(item.rule_id);
    feedbackNotice.value = `已生成规则候选：${candidate.candidate_id}`;
    await loadRuleCandidates();
    await loadFeedbackSummary();
  } catch (err) {
    feedbackError.value = err instanceof Error ? err.message : "转换规则候选失败";
  } finally {
    feedbackBusyId.value = null;
  }
}

function toggleExpectedRule(ruleId: string, checked: boolean) {
  if (checked && !realSampleExpectedIds.value.includes(ruleId)) {
    realSampleExpectedIds.value = [...realSampleExpectedIds.value, ruleId];
    realSampleMustNotIds.value = realSampleMustNotIds.value.filter((id) => id !== ruleId);
  } else if (!checked) {
    realSampleExpectedIds.value = realSampleExpectedIds.value.filter((id) => id !== ruleId);
  }
}

function toggleMustNotRule(ruleId: string, checked: boolean) {
  if (checked && !realSampleMustNotIds.value.includes(ruleId)) {
    realSampleMustNotIds.value = [...realSampleMustNotIds.value, ruleId];
    realSampleExpectedIds.value = realSampleExpectedIds.value.filter((id) => id !== ruleId);
  } else if (!checked) {
    realSampleMustNotIds.value = realSampleMustNotIds.value.filter((id) => id !== ruleId);
  }
}

function toggleBreakGlass() {
  if (!ruleAccess.value.breakGlassAvailable || ruleAccess.value.localDevelopment) return;
  if (breakGlassArmed.value) {
    breakGlassArmed.value = false;
    pendingDeleteRuleId.value = null;
    pendingDeleteRuleVersionId.value = null;
    return;
  }
  const confirmed = window.confirm(
    "确认启用紧急直改？该模式会绕过候选评估与人工审批，仅应用于生产事故处置。",
  );
  if (confirmed) breakGlassArmed.value = true;
}

// Lazy loading: each section fetches its own data on first visit only.
type RulesSection = (typeof props)["activeSection"];

const loadedSections = new Set<RulesSection>();
const loadingSections = new Map<RulesSection, Promise<void>>();

const sectionLoaders: Record<RulesSection, () => Promise<boolean>> = {
  library: async () => {
    const results = await Promise.all([
      runUiTask(
      loadContractTypes,
      (message) => { ruleEditError.value = message; },
      "加载合同类型失败",
      ),
      runUiTask(
      loadRules,
      (message) => { ruleEditError.value = message; },
      "加载规则失败",
      ),
    ]);
    return results.every(Boolean);
  },
  test: async () => {
    const results = await Promise.all([
      runUiTask(
      loadContractTypes,
      (message) => { ruleEditError.value = message; },
      "加载合同类型失败",
      ),
      runUiTask(
      loadRuleList,
      (message) => { ruleEditError.value = message; },
      "加载规则失败",
      ),
    ]);
    return results.every(Boolean);
  },
  candidates: () => runUiTask(
      loadRuleCandidates,
      (message) => { candidateError.value = message; },
      "加载规则候选失败",
    ),
  // loadEvaluation also pulls real samples and feedback used by the dashboard.
  evaluation: async () => {
    await loadEvaluation(false);
    return !evaluationError.value;
  },
  "real-samples": async () => {
    const results = await Promise.all([
      runUiTask(
      loadRealSamples,
      (message) => { realSampleError.value = message; },
      "加载真实样本失败",
      ),
    // The expected/must-not rule pickers need the rule list.
      runUiTask(
      loadRuleList,
      (message) => { realSampleError.value = message; },
      "加载规则失败",
      ),
    ]);
    return results.every(Boolean);
  },
  feedback: () => runUiTask(
      loadFeedbackSummary,
      (message) => { feedbackError.value = message; },
      "加载人工反馈失败",
    ),
  coverage: async () => {
    await refreshCoverageMatrix();
    return !coverageError.value;
  },
};

function ensureSectionLoaded(section: RulesSection): Promise<void> {
  if (loadedSections.has(section)) return Promise.resolve();
  const inFlight = loadingSections.get(section);
  if (inFlight) return inFlight;
  const loading = sectionLoaders[section]()
    .then((succeeded) => {
      if (succeeded) loadedSections.add(section);
    })
    .finally(() => loadingSections.delete(section));
  loadingSections.set(section, loading);
  return loading;
}

watch(
  () => props.activeSection,
  (section) => {
    if (section !== "library" && breakGlassArmed.value) {
      breakGlassArmed.value = false;
      pendingDeleteRuleId.value = null;
      pendingDeleteRuleVersionId.value = null;
    }
    void ensureSectionLoaded(section);
  },
  { immediate: true },
);

watch([ruleScopeFilter, ruleContractTypeFilter], () => {
  if (!selectedRule.value && filteredRules.value.length) {
    selectedRuleId.value = filteredRules.value[0].id;
  }
});

watch(realSampleRuleQuery, (query) => {
  if (!query.trim()) return;
  realSampleExpectedOpen.value = true;
  realSampleMustNotOpen.value = true;
});

watch(
  () => props.identity?.credential_id ?? null,
  () => {
    breakGlassArmed.value = false;
    pendingDeleteRuleId.value = null;
    pendingDeleteRuleVersionId.value = null;
  },
);

watch(
  () => props.feedbackRefreshToken,
  () => {
    if (props.activeSection === "feedback") {
      void runUiTask(
        loadFeedbackSummary,
        (message) => { feedbackError.value = message; },
        "加载人工反馈失败",
      );
    }
  },
);

const scopeOptions: Array<{ label: string; value: "all" | "general" | "dedicated" }> = [
  { label: "全部", value: "all" },
  { label: "通用", value: "general" },
  { label: "专属", value: "dedicated" },
];

const contractTypeClassifications = computed(() =>
  contractTypes.value.map((option) => ({
    ...option,
    count: rules.value.filter((rule) => ruleMatchesBaseFilters(rule) && ruleBelongsToContractType(rule, option.value)).length,
  })),
);

const coverageTopics = [
  {
    topic: "付款与最低承诺",
    match: ["PAYMENT", "PRICE", "PENALTY", "MINIMUM", "COMMITMENT", "价款", "付款", "违约金"],
    next: "用真实样本补充账期、最低消费、阶梯价和总额比例表达。",
  },
  {
    topic: "终止、转让、控制权变更",
    match: ["TERMINATION", "ASSIGNMENT", "CHANGE-OF-CONTROL", "AUTO-RENEW", "解除", "终止", "转让", "控制权"],
    next: "继续校准解除限制、自动续期、转让同意和控制权变更触发表达。",
  },
  {
    topic: "知识产权许可",
    match: ["IP", "LICENSE", "SOURCE", "CODE", "知识产权", "许可", "源代码", "源文件"],
    next: "补行业化成果归属、反向许可、源文件交付和开源组件表达。",
  },
  {
    topic: "责任上限与赔偿",
    match: ["LIABILITY", "DAMAGES", "INDEMN", "责任", "赔偿", "连带", "损失"],
    next: "拆分间接损失、可得利益、惩罚性赔偿和保密/IP 例外责任。",
  },
  {
    topic: "保险、审计、第三方受益",
    match: ["INSURANCE", "AUDIT", "THIRD-PARTY", "BENEFICIARY", "保险", "审计", "第三方"],
    next: "结合人工反馈验证保险、审计权和第三方受益规则是否误报或漏报。",
  },
];

const coverageRows = computed(() =>
  coverageTopics.map((topic) => {
    const topicRules = rules.value.filter((rule) => coverageRuleMatches(rule, topic.match));
    const enabledRules = topicRules.filter((rule) => rule.enabled);
    const missed = countCaseMatches(realSampleSummary.value?.results.flatMap((item) => item.missed) ?? [], topic.match);
    const violations = countCaseMatches(realSampleSummary.value?.results.flatMap((item) => item.violations) ?? [], topic.match);
    const feedbackStats = coverageFeedbackStats(topic.match);
    const source = coverageSourceText(enabledRules);
    const levelState = coverageLevel(enabledRules.length, missed, violations, feedbackStats);
    const priorityState = coveragePriority(missed, violations, feedbackStats);
    return {
      topic: topic.topic,
      source,
      level: levelState.label,
      levelClass: levelState.className,
      priority: priorityState.label,
      priorityClass: priorityState.className,
      next: coverageNextText(topic.next, enabledRules.length, missed, violations, feedbackStats),
    };
  }),
);

function coverageRuleMatches(rule: RuleItem, tokens: string[]): boolean {
  const haystack = [
    rule.id,
    rule.display_id,
    rule.name,
    rule.reference,
    rule.suggestion,
    ...rule.any_of,
    ...rule.keywords,
  ].join(" ").toUpperCase();
  return tokens.some((token) => haystack.includes(token.toUpperCase()));
}

function countCaseMatches(ids: string[], tokens: string[]): number {
  return ids.filter((id) => tokens.some((token) => id.toUpperCase().includes(token.toUpperCase()))).length;
}

function coverageFeedbackStats(tokens: string[]): { confirmed: number; dismissed: number; pending: number } {
  return ruleImprovements.value
    .filter((item) => tokens.some((token) => item.rule_id.toUpperCase().includes(token.toUpperCase()) || item.title.toUpperCase().includes(token.toUpperCase())))
    .reduce(
      (acc, item) => ({
        confirmed: acc.confirmed + item.confirmed,
        dismissed: acc.dismissed + item.dismissed,
        pending: acc.pending + item.pending,
      }),
      { confirmed: 0, dismissed: 0, pending: 0 },
    );
}

function coverageSourceText(rulesForTopic: RuleItem[]): string {
  if (!rulesForTopic.length) return "未覆盖";
  const sourceTypes = new Set<string>();
  for (const rule of rulesForTopic) {
    if (rule.type === "presence") sourceTypes.add("presence");
    if (rule.type === "pattern") sourceTypes.add("patterns");
  }
  return `${Array.from(sourceTypes).join(" + ")} / ${rulesForTopic.length} 条`;
}

function coverageLevel(
  ruleCount: number,
  missed: number,
  violations: number,
  feedbackStats: { confirmed: number; dismissed: number; pending: number },
): { label: string; className: string } {
  if (!ruleCount) return { label: "空白", className: "risk" };
  if (missed || violations || feedbackStats.dismissed > feedbackStats.confirmed) {
    return { label: "需审查", className: "warn" };
  }
  if (ruleCount >= 3 && feedbackStats.pending === 0) return { label: "较高", className: "good" };
  return { label: "中等", className: "warn" };
}

function coveragePriority(
  missed: number,
  violations: number,
  feedbackStats: { confirmed: number; dismissed: number; pending: number },
): { label: string; className: string } {
  if (missed > 0) return { label: "P0", className: "risk" };
  if (violations > 0 || feedbackStats.dismissed > 0) return { label: "P1", className: "risk" };
  if (feedbackStats.pending > 0) return { label: "P2", className: "warn" };
  return { label: "P2", className: "warn" };
}

function coverageNextText(
  base: string,
  ruleCount: number,
  missed: number,
  violations: number,
  feedbackStats: { confirmed: number; dismissed: number; pending: number },
): string {
  const metrics = (
    `当前 ${ruleCount} 条规则，真实样本漏报 ${missed}，违规命中 ${violations}，`
    + `人工确认 ${feedbackStats.confirmed}，误报 ${feedbackStats.dismissed}，待审查 ${feedbackStats.pending}。`
  );
  return `${metrics}${base}`;
}
</script>

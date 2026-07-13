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
          <button class="outline-icon-button" type="button" @click="loadRules">刷新</button>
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
          <button class="text-button" type="button" @click="loadRuleVersions">刷新版本</button>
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
        </div>
      </div>
    </section>

    <RuleTestPage
      v-if="activeSection === 'test'"
      :api-base="apiBase"
      :api-key="apiKey"
      :contract-types="contractTypes"
      :rules="rules"
      @refresh-rules="loadRules"
    />

    <section v-if="activeSection === 'candidates'" class="subsection-panel">
      <div class="panel-head compact">
        <div>
          <h4>规则候选队列</h4>
          <p>查看由人工反馈沉淀出的规则候选；候选必须进入迭代控制台完成隔离评估、质量门禁和审批后才能晋级。</p>
        </div>
        <button class="outline-icon-button" type="button" @click="loadRuleCandidates">刷新</button>
      </div>
      <section v-if="candidateNotice" class="notice" role="status">{{ candidateNotice }}</section>
      <section v-if="candidateError" class="notice error" role="alert">{{ candidateError }}</section>

      <div v-if="ruleCandidates.length" class="candidate-queue">
        <article v-for="candidate in ruleCandidates" :key="candidate.candidate_id" class="candidate-card">
          <div class="feedback-card-head">
            <div>
              <strong>{{ candidate.title }}</strong>
              <small>{{ candidate.candidate_id }} / {{ candidate.rule_id }}</small>
            </div>
            <span :class="['feedback-priority', candidate.priority]">{{ feedbackPriorityText(candidate.priority) }}</span>
          </div>
          <div class="candidate-meta">
            <span>{{ feedbackActionText(candidate.action) }}</span>
            <span>{{ candidateStatusText(candidate.status) }}</span>
            <span>{{ formatDate(candidate.created_at) }}</span>
          </div>
          <p>{{ candidate.recommendation }}</p>
          <div v-if="candidate.examples.length" class="candidate-examples">
            <strong>样例片段</strong>
            <blockquote v-for="example in candidate.examples.slice(0, 3)" :key="example">
              {{ example }}
            </blockquote>
          </div>
          <section v-else class="empty-results compact">暂无样例片段。</section>
          <div class="candidate-provenance-note">
            <strong>训练证据</strong>
            <span>
              内容指纹 {{ candidate.example_fingerprints.length }} 条 · 来源引用 {{ candidate.source_refs.length }} 条
            </span>
            <small>这些证据用于生成候选，不计入本候选质量门禁；同源真实样本会被隔离评估排除。</small>
          </div>
          <div class="candidate-actions">
            <button
              class="primary-button"
              type="button"
              :disabled="candidate.status !== 'open' || candidateBusyId === candidate.candidate_id"
              @click="guideCandidateToIteration(candidate)"
            >
              {{ candidateBusyId === candidate.candidate_id ? "正在创建迭代..." : "前往迭代控制台评估" }}
            </button>
            <button
              class="ghost-button"
              type="button"
              :disabled="candidate.status !== 'open' || candidateBusyId === candidate.candidate_id"
              @click="rejectCandidate(candidate)"
            >
              驳回
            </button>
          </div>
        </article>
      </div>
      <section v-else class="empty-results">暂无规则候选。请先在人工反馈沉淀中点击“转规则候选”。</section>
    </section>

    <section v-if="activeSection === 'evaluation'" class="subsection-panel">
      <div class="panel-head compact">
        <div>
          <h4>评估仪表盘</h4>
          <p>持续观察样本集召回、漏报、违规命中和规则稳定性。</p>
        </div>
        <div class="inline-actions">
          <button class="outline-icon-button" type="button" :disabled="evaluationRefreshing" @click="loadEvaluation(true)">
            刷新并记录
          </button>
          <button class="ghost-button" type="button" :disabled="evaluationRefreshing" @click="resetEvaluationDashboard">
            重置趋势
          </button>
        </div>
      </div>
      <section v-if="evaluationNotice" class="notice success">{{ evaluationNotice }}</section>
      <section v-if="evaluationError" class="notice error" role="alert">{{ evaluationError }}</section>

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

    <section v-if="activeSection === 'real-samples'" class="subsection-panel">
      <div class="panel-head compact">
        <div>
          <h4>真实样本验证</h4>
          <p>登记脱敏后的真实合同片段，持续验证规则在真实场景里的稳定性。</p>
        </div>
        <button class="outline-icon-button" type="button" @click="loadRealSamples">刷新</button>
      </div>
      <section v-if="realSampleError" class="notice error" role="alert">{{ realSampleError }}</section>

      <div class="real-sample-grid">
        <div class="rule-test-panel">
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
          <label class="rule-picker-search">
            <span>搜索规则</span>
            <input
              v-model="realSampleRuleQuery"
              type="search"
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
            <button class="primary-button" type="button" :disabled="!realSampleText.trim()" @click="saveRealSample">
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
                <template v-if="pendingDeleteRealSampleId === item.sample.sample_id">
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
                  <button class="text-button" type="button" @click="editRealSample(item.sample)">编辑</button>
                  <button class="text-button danger" type="button" @click="pendingDeleteRealSampleId = item.sample.sample_id">删除</button>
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
          </div>
        </div>
      </div>
    </section>

    <section v-if="activeSection === 'feedback'" class="subsection-panel">
      <div class="panel-head compact">
        <div>
          <h4>人工反馈沉淀</h4>
          <p>把确认和误报结果转成规则后续优化依据；修改仅用于修订合同原文和导出。</p>
        </div>
        <button class="outline-icon-button" type="button" @click="loadFeedbackSummary">刷新</button>
      </div>
      <section v-if="feedbackNotice" class="notice" role="status">{{ feedbackNotice }}</section>
      <section v-if="feedbackError" class="notice error" role="alert">{{ feedbackError }}</section>

      <div class="feedback-guide" aria-label="人工反馈转换说明">
        <article>
          <strong>转真实样本</strong>
          <p>把已确认或误报的人工审查片段写入“真实样本验证”，用于后续自动检测召回和误报。</p>
        </article>
        <article>
          <strong>转规则候选</strong>
          <p>把同一规则的人工反馈整理成“规则候选队列”，供迭代控制台隔离评估、审批晋级或人工驳回。</p>
        </article>
      </div>

      <div v-if="feedbackSummary" class="evaluation-grid">
        <article class="mini-metric">
          <span>发现项</span>
          <strong>{{ feedbackSummary.findings }}</strong>
          <small>{{ feedbackSummary.reports }} 份报告</small>
        </article>
        <article class="mini-metric">
          <span>待审查</span>
          <strong>{{ feedbackSummary.pending }}</strong>
          <small>需继续沉淀的人工判断</small>
        </article>
        <article class="mini-metric">
          <span>审查结果</span>
          <strong>{{ feedbackSummary.resolved }} / {{ feedbackSummary.confirmed }} / {{ feedbackSummary.dismissed }}</strong>
          <small>修改 / 确认 / 误报</small>
        </article>
        <article class="mini-metric">
          <span>规则反馈</span>
          <strong>{{ feedbackSummary.rule_total }}</strong>
          <small>
            确认 {{ feedbackSummary.rule_confirmed }} / 误报 {{ feedbackSummary.rule_dismissed }}
          </small>
        </article>
      </div>
      <div v-if="ruleImprovements.length" class="feedback-queue">
        <article v-for="item in ruleImprovements.slice(0, 8)" :key="item.rule_id" class="feedback-card">
          <div class="feedback-card-head">
            <div>
              <strong>{{ item.title }}</strong>
              <small>{{ ruleIdentifierText(item.rule_id) }} / 样本 {{ item.total }} / 待审查 {{ item.pending }}</small>
            </div>
            <span :class="['feedback-priority', item.priority]">{{ feedbackPriorityText(item.priority) }}</span>
          </div>
          <div class="feedback-action-row">
            <span>{{ feedbackActionText(item.action) }}</span>
            <small>确认 {{ item.confirmed }} / 误报 {{ item.dismissed }}</small>
          </div>
          <div class="feedback-bars" aria-label="人工反馈比例">
            <span class="confirmed" :style="{ width: `${Math.max(item.confirmed_rate * 100, item.confirmed ? 8 : 0)}%` }"></span>
            <span class="dismissed" :style="{ width: `${Math.max(item.dismissed_rate * 100, item.dismissed ? 8 : 0)}%` }"></span>
          </div>
          <p>{{ item.recommendation }}</p>
          <div class="feedback-card-actions">
            <button
              class="text-button"
              type="button"
              :disabled="feedbackBusyId === item.rule_id || !canConvertFeedbackToRealSample(item)"
              :title="feedbackRealSampleTitle(item)"
              @click="convertFeedbackToRealSample(item)"
            >
              转真实样本
            </button>
            <button
              class="text-button"
              type="button"
              :disabled="feedbackBusyId === item.rule_id"
              @click="convertFeedbackToCandidate(item)"
            >
              转规则候选
            </button>
          </div>
        </article>
      </div>
      <section v-else class="empty-results">暂无可沉淀的规则反馈，请先在报告中确认或标记误报。</section>
    </section>

    <section v-if="activeSection === 'coverage'" class="subsection-panel">
      <div class="panel-head compact">
        <div>
          <h4>覆盖矩阵</h4>
          <p>按风险主题实时检测当前规则、真实样本和人工反馈状态。</p>
          <small v-if="coverageLastChecked" class="reference">最近检测：{{ formatDate(coverageLastChecked) }}</small>
        </div>
        <div class="inline-actions">
          <button class="outline-icon-button" type="button" :disabled="coverageRefreshing" @click="refreshCoverageMatrix">
            {{ coverageRefreshing ? "检测中" : "刷新检测" }}
          </button>
        </div>
      </div>
      <section v-if="coverageError" class="notice error" role="alert">{{ coverageError }}</section>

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
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, ref, watch, type ComputedRef } from "vue";
import type { ApiClient } from "../api";
import { runMutationAndRefresh, runUiTask } from "../asyncTask";
import { createOrReuseCandidateIteration } from "../candidateIteration";
import { canVerifyRealSampleLabel, realSampleProvenancePresentation } from "../datasetPresentation";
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
import type {
  AuthMeResponse,
  ContractTypeOption,
  EvaluationCaseResult,
  EvaluationSummary,
  FeedbackSummary,
  HealthResponse,
  RealSample,
  RuleCandidateItem,
  RuleImprovementItem,
  RuleItem,
  RuleVersion,
  RuleVersionDiff,
} from "../types";

const props = defineProps<{
  apiBase: string;
  apiKey: string;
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
const realSamples = ref<RealSample[]>([]);
const realSampleName = ref("");
const realSampleText = ref("");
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
const latestVersionDiff = ref<RuleVersionDiff | null>(null);
// Shared ApiClient provided by App.vue; ComputedRef keeps apiBase/apiKey reactivity.
const rulesClient = inject("apiClient") as ComputedRef<ApiClient>;
const ruleAccess = computed(() => resolveRuleAccess(props.identity, breakGlassArmed.value));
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

async function loadRuleVersions() {
  ruleVersionError.value = "";
  ruleVersions.value = await rulesClient.value.listRuleVersions();
  latestVersionDiff.value = await rulesClient.value.latestRuleVersionDiff();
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

function feedbackPriorityText(priority: RuleImprovementItem["priority"]): string {
  const labels = {
    high: "高优先级",
    medium: "中优先级",
    low: "低优先级",
  };
  return labels[priority];
}

function feedbackActionText(action: RuleImprovementItem["action"]): string {
  const labels = {
    narrow: "收窄误报",
    promote: "沉淀样本",
    review: "集中审查",
    observe: "继续观察",
  };
  return labels[action];
}

function candidateStatusText(status: RuleCandidateItem["status"]): string {
  const labels = {
    open: "待评审",
    accepted: "已采纳",
    rejected: "已驳回",
  };
  return labels[status];
}

function canConvertFeedbackToRealSample(item: RuleImprovementItem): boolean {
  return item.action === "narrow"
    ? item.dismissed > 0
    : item.confirmed > 0;
}

function feedbackRealSampleTitle(item: RuleImprovementItem): string {
  if (canConvertFeedbackToRealSample(item)) return "将人工审查片段写入真实样本集";
  return item.action === "narrow"
    ? "需要至少一条误报反馈才能生成压制误报样本"
    : "需要至少一条已确认反馈才能生成真实样本";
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

async function loadRealSamples() {
  realSampleError.value = "";
  realSamples.value = await rulesClient.value.listRealSamples();
  realSampleSummary.value = await rulesClient.value.realSamplesSummary();
}

async function saveRealSample() {
  realSampleError.value = "";
  const payload = {
    name: realSampleName.value,
    text: realSampleText.value,
    expected_rule_ids: realSampleExpectedIds.value,
    must_not_hit: realSampleMustNotIds.value,
    source_label: "real_contract",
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
  resetRealSampleRulePicker();
}

function editRealSample(sample: RealSample) {
  resetRealSampleRulePicker();
  editingRealSampleId.value = sample.sample_id;
  realSampleName.value = sample.name;
  realSampleText.value = sample.redacted_text;
  realSampleExpectedIds.value = [...sample.expected_rule_ids];
  realSampleMustNotIds.value = [...sample.must_not_hit];
}

async function deleteRealSample(sampleId: string) {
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

async function loadRuleCandidates() {
  candidateError.value = "";
  ruleCandidates.value = await rulesClient.value.listRuleCandidates();
}

async function guideCandidateToIteration(candidate: RuleCandidateItem) {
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
  candidateNotice.value = "";
  candidateError.value = "";
  candidateBusyId.value = candidate.candidate_id;
  try {
    const result = await rulesClient.value.rejectRuleCandidate(candidate.candidate_id);
    candidateNotice.value = result.message;
    await loadRuleCandidates();
  } catch (err) {
    candidateError.value = err instanceof Error ? err.message : "驳回规则候选失败";
  } finally {
    candidateBusyId.value = null;
  }
}

async function convertFeedbackToRealSample(item: RuleImprovementItem) {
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

const sectionLoaders: Record<RulesSection, () => void> = {
  library: () => {
    void runUiTask(
      loadContractTypes,
      (message) => { ruleEditError.value = message; },
      "加载合同类型失败",
    );
    void runUiTask(
      loadRules,
      (message) => { ruleEditError.value = message; },
      "加载规则失败",
    );
  },
  test: () => {
    void runUiTask(
      loadContractTypes,
      (message) => { ruleEditError.value = message; },
      "加载合同类型失败",
    );
    void runUiTask(
      loadRuleList,
      (message) => { ruleEditError.value = message; },
      "加载规则失败",
    );
  },
  candidates: () => {
    void runUiTask(
      loadRuleCandidates,
      (message) => { candidateError.value = message; },
      "加载规则候选失败",
    );
  },
  // loadEvaluation also pulls real samples and feedback used by the dashboard.
  evaluation: () => {
    void loadEvaluation(false);
  },
  "real-samples": () => {
    void runUiTask(
      loadRealSamples,
      (message) => { realSampleError.value = message; },
      "加载真实样本失败",
    );
    // The expected/must-not rule pickers need the rule list.
    void runUiTask(
      loadRuleList,
      (message) => { realSampleError.value = message; },
      "加载规则失败",
    );
  },
  feedback: () => {
    void runUiTask(
      loadFeedbackSummary,
      (message) => { feedbackError.value = message; },
      "加载人工反馈失败",
    );
  },
  coverage: () => {
    void refreshCoverageMatrix();
  },
};

function ensureSectionLoaded(section: RulesSection) {
  if (loadedSections.has(section)) return;
  loadedSections.add(section);
  sectionLoaders[section]();
}

watch(
  () => props.activeSection,
  (section) => {
    if (section !== "library" && breakGlassArmed.value) {
      breakGlassArmed.value = false;
      pendingDeleteRuleId.value = null;
      pendingDeleteRuleVersionId.value = null;
    }
    ensureSectionLoaded(section);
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



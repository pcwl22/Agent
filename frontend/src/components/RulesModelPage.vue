<!--
  Rules and model page.
  Summarizes rule coverage, span extraction, and CUAD evaluation modules in the workspace.
-->
<template>
  <section class="content-panel">
    <div v-if="activeSection === 'span'" class="panel-head">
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
          <p>按中文/英文、通用/专属和合同类型筛选运行时规则，支持启停和编辑建议。</p>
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
          <section v-if="ruleEditError" class="notice error" role="alert">{{ ruleEditError }}</section>
          <div class="rule-danger-zone">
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
              <button class="ghost-button" type="button" @click="rollbackRuleVersion(version.version_id)">回滚到此版本</button>
              <template v-if="pendingDeleteRuleVersionId === version.version_id">
                <button class="text-button danger" type="button" @click="deleteRuleVersion(version.version_id)">确认删除</button>
                <button class="text-button" type="button" @click="pendingDeleteRuleVersionId = null">取消</button>
              </template>
              <button
                v-else
                class="text-button danger"
                type="button"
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
          <p>查看由人工反馈沉淀出的规则候选，作为后续采纳、驳回或写入正式规则库的依据。</p>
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
          <div class="candidate-actions">
            <button
              class="primary-button"
              type="button"
              :disabled="candidate.status !== 'open' || candidateBusyId === candidate.candidate_id"
              @click="acceptCandidate(candidate)"
            >
              采纳并更新规则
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
          <div class="rule-pick-panel">
            <div>
              <strong>期望命中规则</strong>
              <small>选择应命中的规则标识，用于验证召回。</small>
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
                  <strong>{{ ruleDisplayName(rule) }}</strong>
                  <small>{{ expectedRuleMeta(rule) }}</small>
                </span>
              </label>
            </div>
          </div>
          <div class="rule-pick-panel">
            <div>
              <strong>不应命中规则</strong>
              <small>选择真实样本中不该触发的规则，用于压制误报。</small>
            </div>
            <div class="rule-pick-list compact">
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
          </div>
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
                  <button class="text-button" type="button" @click="editRealSample(item.sample)">编辑</button>
                  <button class="text-button danger" type="button" @click="pendingDeleteRealSampleId = item.sample.sample_id">删除</button>
                </template>
              </div>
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
          <p>把修改和忽略结果转成规则与 Span 后续优化依据。</p>
        </div>
        <button class="outline-icon-button" type="button" @click="loadFeedbackSummary">刷新</button>
      </div>
      <section v-if="feedbackNotice" class="notice" role="status">{{ feedbackNotice }}</section>
      <section v-if="feedbackError" class="notice error" role="alert">{{ feedbackError }}</section>

      <div v-if="feedbackSummary" class="evaluation-grid">
        <article class="mini-metric">
          <span>发现项</span>
          <strong>{{ feedbackSummary.findings }}</strong>
          <small>{{ feedbackSummary.reports }} 份报告</small>
        </article>
        <article class="mini-metric">
          <span>待复核</span>
          <strong>{{ feedbackSummary.pending }}</strong>
          <small>需继续沉淀的人工判断</small>
        </article>
        <article class="mini-metric">
          <span>规则反馈</span>
          <strong>{{ feedbackSummary.rule_confirmed }} / {{ feedbackSummary.rule_dismissed }}</strong>
          <small>确认 / 忽略</small>
        </article>
        <article class="mini-metric">
          <span>Span 反馈</span>
          <strong>{{ feedbackSummary.span_confirmed }} / {{ feedbackSummary.span_dismissed }}</strong>
          <small>{{ feedbackSummary.span_findings }} 条 / 平均置信度 {{ formatPercent(feedbackSummary.span_average_confidence) }}</small>
        </article>
      </div>
      <div v-if="ruleImprovements.length" class="feedback-queue">
        <article v-for="item in ruleImprovements.slice(0, 8)" :key="item.rule_id" class="feedback-card">
          <div class="feedback-card-head">
            <div>
              <strong>{{ item.title }}</strong>
              <small>{{ ruleIdentifierText(item.rule_id) }} / 样本 {{ item.total }} / 待复核 {{ item.pending }}</small>
            </div>
            <span :class="['feedback-priority', item.priority]">{{ feedbackPriorityText(item.priority) }}</span>
          </div>
          <div class="feedback-action-row">
            <span>{{ feedbackActionText(item.action) }}</span>
            <small>确认 {{ item.confirmed + item.resolved }} / 忽略 {{ item.dismissed }}</small>
          </div>
          <div class="feedback-bars" aria-label="人工反馈比例">
            <span class="confirmed" :style="{ width: `${Math.max(item.confirmed_rate * 100, item.confirmed || item.resolved ? 8 : 0)}%` }"></span>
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
      <section v-else class="empty-results">暂无可沉淀的规则反馈，请先在报告中确认、忽略或修改发现项。</section>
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
import { computed, onMounted, ref, watch } from "vue";
import { ApiClient } from "../api";
import {
  categoryText,
  languageText,
  riskText,
  ruleBelongsToContractType,
  ruleDisplayId,
  ruleDisplayName,
  ruleLanguage,
  ruleScope,
  ruleScopeText,
} from "../ruleDisplay";
import RuleTestPage from "./RuleTestPage.vue";
import type {
  ContractTypeOption,
  EvaluationCaseResult,
  EvaluationSummary,
  FeedbackSummary,
  HealthResponse,
  RealSample,
  ReviewModelMode,
  RuleCandidateItem,
  RuleImprovementItem,
  RuleItem,
  RuleVersion,
  RuleVersionDiff,
} from "../types";

const props = defineProps<{
  selectedModel: ReviewModelMode;
  apiBase: string;
  apiKey: string;
  health: HealthResponse | null;
  activeSection: "library" | "test" | "candidates" | "real-samples" | "feedback" | "coverage" | "span" | "evaluation";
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
const contractTypes = ref<ContractTypeOption[]>([{ label: "全部合同", value: "all" }]);
const selectedRuleId = ref<string | null>(null);
const pendingDeleteRuleId = ref<string | null>(null);
const ruleLanguageFilter = ref<"all" | "zh" | "en">("all");
const ruleScopeFilter = ref<"all" | "general" | "dedicated">("all");
const ruleContractTypeFilter = ref("all");
const expectedRuleLanguageFilter = ref<"all" | "zh" | "en">("all");
const evaluation = ref<EvaluationSummary | null>(null);
const realSampleSummary = ref<EvaluationSummary | null>(null);
const feedbackSummary = ref<FeedbackSummary | null>(null);
const ruleImprovements = ref<RuleImprovementItem[]>([]);
const ruleCandidates = ref<RuleCandidateItem[]>([]);
const realSamples = ref<RealSample[]>([]);
const realSampleName = ref("");
const realSampleText = ref("");
const realSampleExpectedIds = ref<string[]>([]);
const realSampleMustNotIds = ref<string[]>([]);
const editingRealSampleId = ref<string | null>(null);
const pendingDeleteRealSampleId = ref<string | null>(null);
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
const ruleVersions = ref<RuleVersion[]>([]);
const latestVersionDiff = ref<RuleVersionDiff | null>(null);
const rulesClient = computed(() => new ApiClient(props.apiBase, props.apiKey));
const filteredRules = computed(() =>
  rules.value.filter((rule) =>
    ruleMatchesBaseFilters(rule)
    && ruleAppliesToFilter(rule, ruleContractTypeFilter.value),
  ),
);
const filteredExpectedRules = computed(() =>
  rules.value.filter((rule) =>
    expectedRuleLanguageFilter.value === "all" || ruleLanguage(rule) === expectedRuleLanguageFilter.value,
  ),
);
const realSampleResultMap = computed(() => {
  const pairs = realSampleSummary.value?.results.map((result) => [result.file, result] as const) ?? [];
  return new Map<string, EvaluationCaseResult>(pairs);
});
const realSampleCards = computed(() =>
  realSamples.value.map((sample) => ({
    sample,
    result: realSampleResultMap.value.get(sample.sample_id)
      ?? realSampleResultMap.value.get(sample.name)
      ?? null,
  })),
);
const selectedRule = computed(() =>
  filteredRules.value.find((rule) => rule.id === selectedRuleId.value) ?? filteredRules.value[0] ?? null,
);
const sectionTitle = computed(() => {
  if (props.activeSection === "library") return "规则库管理";
  if (props.activeSection === "test") return "测试文本";
  if (props.activeSection === "candidates") return "规则候选队列";
  if (props.activeSection === "real-samples") return "真实样本验证";
  if (props.activeSection === "feedback") return "人工反馈沉淀";
  if (props.activeSection === "coverage") return "覆盖矩阵";
  if (props.activeSection === "evaluation") return "评估仪表盘";
  return "Span 抽取模型";
});
const sectionDescription = computed(() => {
  if (props.activeSection === "library") return "按语言、合同类型和通用/专属范围管理当前运行时规则库。";
  if (props.activeSection === "test") return "粘贴条款片段，快速验证当前规则库会命中哪些风险发现。";
  if (props.activeSection === "candidates") return "查看人工反馈沉淀出的规则候选。";
  if (props.activeSection === "real-samples") return "登记脱敏后的真实合同片段，持续验证规则在真实场景里的稳定性。";
  if (props.activeSection === "feedback") return "把修改和忽略结果转成规则与 Span 后续优化依据。";
  if (props.activeSection === "coverage") return "按风险主题查看当前检测来源与建议的下一步补强方向。";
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

async function loadContractTypes() {
  contractTypes.value = await rulesClient.value.listContractTypes();
}

async function updateSelectedRule(patch: Partial<RuleItem>) {
  if (!selectedRule.value) return;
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
  return (ruleLanguageFilter.value === "all" || ruleLanguage(rule) === ruleLanguageFilter.value)
    && (ruleScopeFilter.value === "all" || ruleScope(rule) === ruleScopeFilter.value);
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
  if (!selectedRule.value) return;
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
    review: "集中复核",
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
    : item.confirmed + item.resolved > 0;
}

function feedbackRealSampleTitle(item: RuleImprovementItem): string {
  if (canConvertFeedbackToRealSample(item)) return "将人工复核片段写入真实样本集";
  return item.action === "narrow"
    ? "需要至少一条已忽略反馈才能生成压制误报样本"
    : "需要至少一条已确认或已修复反馈才能生成真实样本";
}

async function loadEvaluation() {
  evaluation.value = await rulesClient.value.evaluationSummary();
  await loadRealSamples();
  await loadFeedbackSummary();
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
  try {
    if (editingRealSampleId.value) {
      await rulesClient.value.updateRealSample(editingRealSampleId.value, payload);
    } else {
      await rulesClient.value.createRealSample(payload);
    }
  } catch (err) {
    realSampleError.value = err instanceof Error ? err.message : "保存真实样本失败";
    return;
  }
  resetRealSampleForm();
  await loadRealSamples();
}

function resetRealSampleForm() {
  editingRealSampleId.value = null;
  realSampleName.value = "";
  realSampleText.value = "";
  realSampleExpectedIds.value = [];
  realSampleMustNotIds.value = [];
}

function editRealSample(sample: RealSample) {
  editingRealSampleId.value = sample.sample_id;
  realSampleName.value = sample.name;
  realSampleText.value = sample.redacted_text;
  realSampleExpectedIds.value = [...sample.expected_rule_ids];
  realSampleMustNotIds.value = [...sample.must_not_hit];
}

async function deleteRealSample(sampleId: string) {
  realSampleError.value = "";
  try {
    await rulesClient.value.deleteRealSample(sampleId);
  } catch (err) {
    realSampleError.value = err instanceof Error ? err.message : "删除真实样本失败";
    return;
  }
  pendingDeleteRealSampleId.value = null;
  if (editingRealSampleId.value === sampleId) {
    resetRealSampleForm();
  }
  await loadRealSamples();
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

async function acceptCandidate(candidate: RuleCandidateItem) {
  candidateNotice.value = "";
  candidateError.value = "";
  candidateBusyId.value = candidate.candidate_id;
  try {
    const result = await rulesClient.value.acceptRuleCandidate(candidate.candidate_id);
    candidateNotice.value = result.version?.version_id
      ? `已采纳并保存规则版本：${result.version.version_id}`
      : result.message;
    await loadRules();
    await loadRuleCandidates();
    await loadRealSamples();
    await loadEvaluation();
  } catch (err) {
    candidateError.value = err instanceof Error ? err.message : "采纳规则候选失败";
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

function formatPercent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

function formatDate(value: string): string {
  return new Date(value).toLocaleString();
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

onMounted(() => {
  void loadContractTypes();
  void loadRules();
  void loadEvaluation();
  void loadRuleCandidates();
  if (props.activeSection === "coverage") {
    void refreshCoverageMatrix();
  }
});

watch([ruleLanguageFilter, ruleScopeFilter, ruleContractTypeFilter], () => {
  if (!selectedRule.value && filteredRules.value.length) {
    selectedRuleId.value = filteredRules.value[0].id;
  }
});

watch(
  () => props.activeSection,
  (section) => {
    if (section === "coverage" && !coverageLastChecked.value) {
      void refreshCoverageMatrix();
    }
  },
);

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

const languageOptions: Array<{ label: string; value: "all" | "zh" | "en" }> = [
  { label: "全部", value: "all" },
  { label: "中文", value: "zh" },
  { label: "English", value: "en" },
];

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
        confirmed: acc.confirmed + item.confirmed + item.resolved,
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
    if (rule.id.includes("CUAD")) sourceTypes.add("CUAD");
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
    return { label: "需复核", className: "warn" };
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
    + `人工确认 ${feedbackStats.confirmed}，忽略 ${feedbackStats.dismissed}，待复核 ${feedbackStats.pending}。`
  );
  return `${metrics}${base}`;
}
</script>



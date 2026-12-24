/*
 * Deterministic API fixtures for the visual-regression and rules-workspace specs.
 *
 * Every value is fixed (no Date.now, no random ids) so a screenshot can be
 * compared byte-for-byte across runs on the same platform. The fixture server
 * also keeps mutable state so the behavioural spec can assert that mutations
 * reach the API and the UI updates.
 */
import { expect, type Page, type Route } from "@playwright/test";
import type {
  AuthMeResponse,
  ContractTypeOption,
  EvaluationSummary,
  FeedbackSummary,
  HealthResponse,
  IterationMetrics,
  IterationRun,
  RealSample,
  RuleCandidateItem,
  RuleImprovementItem,
  RuleItem,
  RuleVersion,
  RuleVersionDiff,
  SecurityPolicy,
} from "../../src/types";

const hex = (char: string) => char.repeat(64);

export const visualHealth: HealthResponse = {
  status: "ok",
  llm_enabled: false,
  auth_enabled: true,
  persistent_store: "postgres",
  iteration_auto_promote_enabled: false,
  max_upload_mb: 20,
  rule_count: 3,
  rules_ready: true,
};

export const visualIdentity: AuthMeResponse = {
  schema_version: 1,
  actor_id: "visual-checker",
  tenant_id: "tenant-visual",
  credential_id: "visual-credential",
  auth_method: "session",
  local_development: false,
  roles: ["system_admin"],
  scopes: ["*"],
  capabilities: {
    contract_review: true,
    evaluation_read: true,
    evaluation_write: true,
    evaluation_verify: true,
    rules_read: true,
    rules_test: true,
    rules_break_glass: true,
    rules_version_write: true,
    iteration_evaluate: true,
    iteration_read: true,
    iteration_deploy: true,
    iteration_approve: true,
    iteration_rollback: true,
    iteration_delete: true,
    audit_read: true,
  },
};

export const visualSecurityPolicy: SecurityPolicy = {
  auth_enabled: true,
  tenant_isolation: "row_level",
  data_redaction: "enabled",
  retention_policy: "operator_managed",
  audit_logging: "append_only",
  external_llm_processing: "deny",
};

export const visualContractTypes: ContractTypeOption[] = [
  { value: "all", label: "全部合同" },
  { value: "purchase", label: "采购合同" },
  { value: "technology", label: "技术服务合同" },
  { value: "lease", label: "租赁合同" },
];

export const visualRules: RuleItem[] = [
  {
    id: "R-PAYMENT-CYCLE",
    display_id: "付款周期",
    language: "zh",
    name: "付款周期约定",
    type: "pattern",
    finding_type: "risky_clause",
    risk_level: "high",
    enabled: true,
    reference: "采购管理制度 第三条",
    suggestion: "约定验收合格后六十日内付款。",
    keywords: [],
    any_of: ["付款期限", "付款周期", "付款日"],
    none_of: ["即时付款"],
    capture_hint: "付款周期",
    value_kind: "duration",
    unit_label: "日",
    threshold: null,
    compare: "gte",
    contract_types: ["purchase"],
    exclude_contract_types: [],
    applicable_contract_types: ["purchase"],
  },
  {
    id: "R-CONFIDENTIALITY",
    display_id: "保密义务",
    language: "zh",
    name: "保密义务条款",
    type: "presence",
    finding_type: "missing_clause",
    risk_level: "medium",
    enabled: true,
    reference: "合同管理办法 第十二条",
    suggestion: "补充保密范围、期限和违约责任。",
    keywords: ["保密", "商业秘密"],
    any_of: [],
    none_of: [],
    capture_hint: "",
    value_kind: "",
    unit_label: "",
    threshold: null,
    compare: "",
    contract_types: [],
    exclude_contract_types: [],
    applicable_contract_types: ["purchase", "technology"],
  },
  {
    id: "R-LIABILITY-CAP",
    display_id: "责任上限",
    language: "en",
    name: "Liability cap",
    type: "pattern",
    finding_type: "risky_clause",
    risk_level: "low",
    enabled: false,
    reference: "Global playbook 4.2",
    suggestion: "Cap aggregate liability at fees paid in the last 12 months.",
    keywords: [],
    any_of: ["liability shall not exceed"],
    none_of: [],
    capture_hint: "",
    value_kind: "amount",
    unit_label: "元",
    threshold: null,
    compare: "",
    contract_types: ["lease"],
    exclude_contract_types: ["purchase"],
    applicable_contract_types: ["lease"],
  },
];

export const visualRuleVersions: RuleVersion[] = [
  {
    version_id: "rv-2026-10-27-02",
    created_at: "2026-10-27T02:15:00Z",
    message: "前端保存：收窄付款周期规则",
    rule_count: 3,
  },
  {
    version_id: "rv-2026-10-26-01",
    created_at: "2026-10-26T09:40:00Z",
    message: "发布 0.2.0 规则基线",
    rule_count: 3,
  },
];

export const visualVersionDiff: RuleVersionDiff = {
  base_version_id: "rv-2026-10-26-01",
  target_version_id: "rv-2026-10-27-02",
  added: [],
  removed: [],
  modified: [
    {
      rule_id: "R-PAYMENT-CYCLE",
      name: "付款周期约定",
      fields: ["suggestion", "contract_types"],
    },
  ],
  summary: { added: 0, removed: 0, modified: 1 },
};

const sampleOne: RealSample = {
  sample_id: "sample-payment-001",
  name: "技术服务合同 / 付款条款",
  source_label: "real_contract",
  review_perspective: "neutral",
  redacted_text: "甲方应在验收合格后一百二十日内支付技术服务费。",
  expected_rule_ids: ["R-PAYMENT-CYCLE"],
  must_not_hit: [],
  example_fingerprints: [hex("a")],
  source_refs: ["contract:tech-2026-014"],
  provenance_schema: "real-sample-provenance/v1",
  provenance_version: 1,
  split: "validation",
  label_provenance: {
    policy: "complete",
    status: "verified",
    source: "manual",
    derived_from_prediction: false,
    label_fingerprint: hex("b"),
    labeled_by: "reviewer-2",
    labeled_at: "2026-10-25T03:00:00Z",
    verified_by: "visual-checker",
    verified_at: "2026-10-25T05:00:00Z",
  },
  created_at: "2026-10-25T02:30:00Z",
};

const sampleTwo: RealSample = {
  sample_id: "sample-confidentiality-002",
  name: "采购合同 / 保密条款",
  source_label: "feedback",
  review_perspective: "party_a",
  redacted_text: "双方应对本合同内容承担保密义务，期限为三年。",
  expected_rule_ids: ["R-CONFIDENTIALITY"],
  must_not_hit: ["R-PAYMENT-CYCLE"],
  example_fingerprints: [hex("c"), hex("d")],
  source_refs: ["review:report-2026-1018"],
  provenance_schema: "real-sample-provenance/v1",
  provenance_version: 1,
  split: "quarantine",
  label_provenance: {
    policy: "complete",
    status: "provisional",
    source: "feedback",
    derived_from_prediction: false,
    label_fingerprint: hex("e"),
    labeled_by: "reviewer-3",
    labeled_at: "2026-10-26T01:00:00Z",
    verified_by: null,
    verified_at: null,
  },
  created_at: "2026-10-26T00:45:00Z",
};

export const visualRealSamples: RealSample[] = [sampleOne, sampleTwo];

export const visualSampleSummary: EvaluationSummary = {
  cases: 2,
  passed: 1,
  failed: 1,
  average_recall: 0.75,
  missed: 1,
  violations: 0,
  unexpected: 1,
  results: [
    {
      file: sampleOne.sample_id,
      recall: 1,
      passed: true,
      matched: ["R-PAYMENT-CYCLE"],
      missed: [],
      violations: [],
      unexpected: [],
    },
    {
      file: sampleTwo.sample_id,
      recall: 0.5,
      passed: false,
      matched: [],
      missed: ["R-CONFIDENTIALITY"],
      violations: [],
      unexpected: ["R-PAYMENT-CYCLE"],
    },
  ],
  trend: [
    {
      created_at: "2026-10-26T06:00:00Z",
      cases: 2,
      passed: 1,
      failed: 1,
      average_recall: 0.75,
      missed: 1,
      violations: 0,
      unexpected: 1,
    },
  ],
};

export const visualFeedbackSummary: FeedbackSummary = {
  reports: 12,
  findings: 48,
  pending: 9,
  confirmed: 27,
  dismissed: 10,
  resolved: 2,
  span_findings: 31,
  span_confirmed: 19,
  span_dismissed: 7,
  span_average_confidence: 0.82,
  rule_total: 3,
  rule_pending: 1,
  rule_confirmed: 2,
  rule_dismissed: 1,
};

export const visualImprovements: RuleImprovementItem[] = [
  {
    rule_id: "R-PAYMENT-CYCLE",
    title: "付款周期条款",
    total: 18,
    confirmed: 12,
    dismissed: 5,
    pending: 1,
    confirmed_rate: 0.67,
    dismissed_rate: 0.28,
    priority: "high",
    action: "narrow",
    recommendation: "收窄“付款”触发词，避免把即时付款误判为长周期。",
  },
  {
    rule_id: "R-CONFIDENTIALITY",
    title: "保密义务条款",
    total: 9,
    confirmed: 6,
    dismissed: 2,
    pending: 1,
    confirmed_rate: 0.67,
    dismissed_rate: 0.22,
    priority: "medium",
    action: "promote",
    recommendation: "把已确认片段沉淀为真实样本，稳定召回。",
  },
];

export const visualCandidates: RuleCandidateItem[] = [
  {
    candidate_id: "cand-payment-narrow-01",
    rule_id: "R-PAYMENT-CYCLE",
    title: "收窄付款周期误报范围",
    action: "narrow",
    priority: "high",
    recommendation: "排除“即时付款”“款到发货”等即时结算表述，保留长周期付款命中。",
    examples: ["甲方应在验收合格后一百二十日内付款。", "款到发货，付款期限为当日。"],
    example_fingerprints: [hex("1"), hex("2")],
    source_refs: ["review:report-2026-1018"],
    status: "open",
    source: "manual",
    fingerprint: hex("3"),
    created_by: "reviewer-2",
    created_at: "2026-10-26T04:20:00Z",
  },
  {
    candidate_id: "cand-confidentiality-promote-02",
    rule_id: "R-CONFIDENTIALITY",
    title: "补充保密条款样本",
    action: "promote",
    priority: "medium",
    recommendation: "将三条已确认的保密条款沉淀为验证集样本，用于门禁回归。",
    examples: ["双方应对本合同内容承担保密义务，期限为三年。"],
    example_fingerprints: [hex("4")],
    source_refs: [],
    status: "open",
    source: "manual",
    fingerprint: null,
    created_by: "reviewer-3",
    created_at: "2026-10-26T06:10:00Z",
  },
];

const baselineMetrics: IterationMetrics = {
  cases: 42,
  passed: 38,
  failed: 4,
  average_recall: 0.904,
  missed: 3,
  violations: 1,
  unexpected: 2,
};

const candidateMetrics: IterationMetrics = {
  cases: 42,
  passed: 41,
  failed: 1,
  average_recall: 0.976,
  missed: 1,
  violations: 0,
  unexpected: 1,
};

function iterationRun(index: number, status: IterationRun["status"]): IterationRun {
  return {
    iteration_id: `iter-visual-${index}`,
    candidate_id: index === 0
      ? "cand-payment-narrow-01"
      : `cand-visual-${String(index).padStart(2, "0")}`,
    mode: index === 0 ? "manual" : "shadow",
    status,
    baseline_revision: 212 - index,
    policy: { minimum_cases: 30, average_recall_drop: 0.02 },
    result: {},
    created_at: "2026-10-27T01:00:00Z",
    updated_at: `2026-10-27T0${Math.min(index + 1, 9)}:00:00Z`,
  };
}

export const visualIterations: IterationRun[] = [
  iterationRun(0, "awaiting_approval"),
  iterationRun(1, "promoted"),
  iterationRun(2, "blocked"),
  iterationRun(3, "evaluated"),
  iterationRun(4, "rolled_back"),
  iterationRun(5, "failed"),
];

export const visualIterationDetail: IterationRun = {
  ...visualIterations[0],
  approved_by: null,
  result: {
    baseline: baselineMetrics,
    candidate: candidateMetrics,
    quality_gate: {
      passed: true,
      policy: { minimum_cases: 30, average_recall_drop: 0.02 },
      gates: [
        { name: "minimum_cases", observed: 42, threshold: 30, passed: true },
        { name: "average_recall_drop", observed: 0.072, threshold: 0.02, passed: true },
        { name: "failed_increase", observed: -3, threshold: 0, passed: true },
        { name: "missed_increase", observed: -2, threshold: 0, passed: true },
        { name: "violations_increase", observed: -1, threshold: 0, passed: true },
        { name: "unexpected_increase", observed: -1, threshold: 0, passed: true },
      ],
    },
    artifact_sha256: hex("b"),
    evaluation_dataset_sha256: hex("c"),
    dataset_identity: {
      schema: "iteration-dataset/v1",
      counts: {
        builtin_included: 40,
        real_observed: 4,
        real_included: 2,
        real_excluded: 2,
        total_included: 42,
      },
      excluded_by_reason: { unverified_labels: 1, candidate_fingerprint_overlap: 1 },
      candidate_evidence_sha256: hex("d"),
      real_sample_root_sha256: hex("e"),
      included_fingerprint_sha256: hex("f"),
      dataset_root_sha256: hex("a"),
    },
  },
  events: [
    {
      id: 1,
      event_type: "iteration.created",
      detail: { candidate_id: "cand-payment-narrow-01", mode: "manual" },
      created_at: "2026-10-27T01:00:00Z",
    },
    {
      id: 2,
      event_type: "iteration.evaluated",
      detail: { cases: 42, passed: 41, failed: 1 },
      created_at: "2026-10-27T01:03:00Z",
    },
    {
      id: 3,
      event_type: "iteration.awaiting_approval",
      detail: { gates_passed: 6 },
      created_at: "2026-10-27T01:04:00Z",
    },
  ],
};

export interface VisualApiState {
  identity: AuthMeResponse;
  health: HealthResponse;
  rules: RuleItem[];
  versions: RuleVersion[];
  versionDiff: RuleVersionDiff;
  realSamples: RealSample[];
  sampleSummary: EvaluationSummary;
  feedbackSummary: FeedbackSummary;
  improvements: RuleImprovementItem[];
  candidates: RuleCandidateItem[];
  iterations: IterationRun[];
  iterationDetail: IterationRun;
  unhandled: string[];
  mutations: string[];
  versionSequence: number;
  sampleSequence: number;
}

export function createVisualApiState(): VisualApiState {
  return {
    identity: structuredClone(visualIdentity),
    health: structuredClone(visualHealth),
    rules: structuredClone(visualRules),
    versions: structuredClone(visualRuleVersions),
    versionDiff: structuredClone(visualVersionDiff),
    realSamples: structuredClone(visualRealSamples),
    sampleSummary: structuredClone(visualSampleSummary),
    feedbackSummary: structuredClone(visualFeedbackSummary),
    improvements: structuredClone(visualImprovements),
    candidates: structuredClone(visualCandidates),
    iterations: structuredClone(visualIterations),
    iterationDetail: structuredClone(visualIterationDetail),
    unhandled: [],
    mutations: [],
    versionSequence: 3,
    sampleSequence: 3,
  };
}

function pageOf<T>(items: T[]): { items: T[]; next_cursor: null; has_more: false } {
  return { items, next_cursor: null, has_more: false };
}

function json(route: Route, status: number, body: unknown) {
  return route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
}

/**
 * Installs the deterministic fixture API. The same state backs reads and
 * writes so behavioural assertions can verify that a mutation was persisted.
 */
export async function installVisualApi(page: Page, state: VisualApiState = createVisualApiState()) {
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^\/api/, "");
    const method = request.method();
    const mutation = (label: string) => state.mutations.push(`${method} ${label}`);

    if (path === "/tenant-status" || path === "/health") return json(route, 200, state.health);
    if (path === "/auth/me") return json(route, 200, state.identity);
    if (path === "/auth/login" && method === "POST") return json(route, 200, state.identity);
    if (path === "/auth/logout" && method === "POST") return json(route, 200, { ok: true });
    if (path === "/security/policy") return json(route, 200, visualSecurityPolicy);
    if (path === "/contract-types") return json(route, 200, visualContractTypes);
    if (path === "/reports") return json(route, 200, pageOf([]));
    if (path === "/contracts") return json(route, 200, pageOf([]));
    if (path === "/evaluation/summary") return json(route, 200, state.sampleSummary);

    if (path === "/rules" && method === "GET") return json(route, 200, state.rules);
    if (path.startsWith("/rules/versions")) {
      if (path === "/rules/versions/latest-diff") return json(route, 200, state.versionDiff);
      if (path === "/rules/versions" && method === "GET") return json(route, 200, pageOf(state.versions));
      if (path === "/rules/versions" && method === "POST") {
        state.versionSequence += 1;
        const version: RuleVersion = {
          version_id: `rv-2026-10-27-0${state.versionSequence}`,
          created_at: "2026-10-27T04:30:00Z",
          message: "前端保存：视觉测试版本",
          rule_count: state.rules.length,
        };
        state.versions = [version, ...state.versions];
        mutation("rules/versions");
        return json(route, 200, version);
      }
      const rollback = path.match(/^\/rules\/versions\/([^/]+)\/rollback$/);
      if (rollback && method === "POST") {
        mutation(`rules/versions/${rollback[1]}/rollback`);
        return route.fulfill({ status: 204, body: "" });
      }
      const versionDelete = path.match(/^\/rules\/versions\/([^/]+)$/);
      if (versionDelete && method === "DELETE") {
        state.versions = state.versions.filter((item) => item.version_id !== versionDelete[1]);
        mutation(`rules/versions/${versionDelete[1]}`);
        return route.fulfill({ status: 204, body: "" });
      }
    }

    const ruleMatch = path.match(/^\/rules\/([^/]+)$/);
    if (ruleMatch) {
      const ruleId = decodeURIComponent(ruleMatch[1]);
      if (method === "PATCH") {
        const patch = JSON.parse(request.postData() ?? "{}") as Partial<RuleItem>;
        const current = state.rules.find((item) => item.id === ruleId);
        if (!current) return json(route, 404, { detail: "rule not found" });
        const updated = { ...current, ...patch };
        state.rules = state.rules.map((item) => (item.id === ruleId ? updated : item));
        mutation(`rules/${ruleId}`);
        return json(route, 200, updated);
      }
      if (method === "DELETE") {
        state.rules = state.rules.filter((item) => item.id !== ruleId);
        mutation(`rules/${ruleId}`);
        return route.fulfill({ status: 204, body: "" });
      }
    }

    if (path === "/evaluation/summary") return json(route, 200, state.sampleSummary);
    if (path === "/evaluation/runs" && method === "POST") {
      mutation("evaluation/runs");
      return json(route, 200, state.sampleSummary);
    }
    if (path === "/evaluation/runs" && method === "DELETE") {
      mutation("evaluation/runs");
      return route.fulfill({ status: 204, body: "" });
    }
    if (path === "/evaluation/real-samples/summary") return json(route, 200, state.sampleSummary);
    if (path === "/evaluation/real-samples" && method === "GET") {
      return json(route, 200, pageOf(state.realSamples));
    }
    if (path === "/evaluation/real-samples" && method === "POST") {
      const payload = JSON.parse(request.postData() ?? "{}") as Record<string, unknown>;
      state.sampleSequence += 1;
      const sample: RealSample = {
        sample_id: `sample-visual-${state.sampleSequence}`,
        name: String(payload.name ?? "新样本"),
        source_label: String(payload.source_label ?? "real_contract"),
        review_perspective: (payload.review_perspective as RealSample["review_perspective"]) ?? "neutral",
        redacted_text: String(payload.text ?? ""),
        expected_rule_ids: (payload.expected_rule_ids as string[]) ?? [],
        must_not_hit: (payload.must_not_hit as string[]) ?? [],
        example_fingerprints: [hex("9")],
        source_refs: [],
        provenance_schema: "real-sample-provenance/v1",
        provenance_version: 1,
        split: "quarantine",
        label_provenance: {
          policy: "complete",
          status: "provisional",
          source: "manual",
          derived_from_prediction: false,
          label_fingerprint: hex("8"),
          labeled_by: state.identity.actor_id,
          labeled_at: "2026-10-27T04:30:00Z",
          verified_by: null,
          verified_at: null,
        },
        created_at: "2026-10-27T04:30:00Z",
      };
      state.realSamples = [sample, ...state.realSamples];
      mutation("evaluation/real-samples");
      return json(route, 200, sample);
    }
    const sampleMatch = path.match(/^\/evaluation\/real-samples\/([^/]+)$/);
    if (sampleMatch) {
      const sampleId = decodeURIComponent(sampleMatch[1]);
      if (method === "PATCH") {
        const payload = JSON.parse(request.postData() ?? "{}") as Record<string, unknown>;
        const current = state.realSamples.find((item) => item.sample_id === sampleId);
        if (!current) return json(route, 404, { detail: "sample not found" });
        const updated: RealSample = {
          ...current,
          name: String(payload.name ?? current.name),
          redacted_text: String(payload.text ?? current.redacted_text),
          expected_rule_ids: (payload.expected_rule_ids as string[]) ?? current.expected_rule_ids,
          must_not_hit: (payload.must_not_hit as string[]) ?? current.must_not_hit,
          review_perspective: (payload.review_perspective as RealSample["review_perspective"])
            ?? current.review_perspective,
        };
        state.realSamples = state.realSamples.map((item) => (item.sample_id === sampleId ? updated : item));
        mutation(`evaluation/real-samples/${sampleId}`);
        return json(route, 200, updated);
      }
      if (method === "DELETE") {
        state.realSamples = state.realSamples.filter((item) => item.sample_id !== sampleId);
        mutation(`evaluation/real-samples/${sampleId}`);
        return route.fulfill({ status: 204, body: "" });
      }
    }
    const verifyMatch = path.match(/^\/evaluation\/real-samples\/([^/]+)\/verify$/);
    if (verifyMatch && method === "POST") {
      const payload = JSON.parse(request.postData() ?? "{}") as Record<string, unknown>;
      const sampleId = decodeURIComponent(verifyMatch[1]);
      const current = state.realSamples.find((item) => item.sample_id === sampleId);
      if (!current) return json(route, 404, { detail: "sample not found" });
      const updated: RealSample = {
        ...current,
        split: (payload.split as RealSample["split"]) ?? "validation",
        label_provenance: {
          ...current.label_provenance,
          status: "verified",
          verified_by: state.identity.actor_id,
          verified_at: "2026-10-27T04:30:00Z",
        },
      };
      state.realSamples = state.realSamples.map((item) => (item.sample_id === sampleId ? updated : item));
      mutation(`evaluation/real-samples/${sampleId}/verify`);
      return json(route, 200, updated);
    }

    if (path === "/feedback/summary") return json(route, 200, state.feedbackSummary);
    if (path === "/feedback/rule-improvements") return json(route, 200, state.improvements);
    if (path === "/feedback/rule-candidates" && method === "GET") {
      return json(route, 200, pageOf(state.candidates.filter((item) => item.status === "open")));
    }
    const rejectMatch = path.match(/^\/feedback\/rule-candidates\/([^/]+)\/reject$/);
    if (rejectMatch && method === "POST") {
      const candidateId = decodeURIComponent(rejectMatch[1]);
      const current = state.candidates.find((item) => item.candidate_id === candidateId);
      if (!current) return json(route, 404, { detail: "candidate not found" });
      const rejected: RuleCandidateItem = { ...current, status: "rejected" };
      state.candidates = state.candidates.map((item) => (
        item.candidate_id === candidateId ? rejected : item
      ));
      mutation(`feedback/rule-candidates/${candidateId}/reject`);
      return json(route, 200, { candidate: rejected, message: "规则候选已驳回" });
    }
    const convertSampleMatch = path.match(/^\/feedback\/rule-improvements\/([^/]+)\/real-sample$/);
    if (convertSampleMatch && method === "POST") {
      const ruleId = decodeURIComponent(convertSampleMatch[1]);
      state.sampleSequence += 1;
      const sample: RealSample = {
        sample_id: `sample-feedback-${state.sampleSequence}`,
        name: `反馈沉淀样本 ${ruleId}`,
        source_label: "feedback",
        review_perspective: "neutral",
        redacted_text: "由人工反馈沉淀的脱敏片段。",
        expected_rule_ids: [ruleId],
        must_not_hit: [],
        example_fingerprints: [hex("7")],
        source_refs: [],
        provenance_schema: "real-sample-provenance/v1",
        provenance_version: 1,
        split: "quarantine",
        label_provenance: {
          policy: "complete",
          status: "provisional",
          source: "feedback",
          derived_from_prediction: false,
          label_fingerprint: hex("6"),
          labeled_by: state.identity.actor_id,
          labeled_at: "2026-10-27T04:30:00Z",
          verified_by: null,
          verified_at: null,
        },
        created_at: "2026-10-27T04:30:00Z",
      };
      state.realSamples = [sample, ...state.realSamples];
      mutation(`feedback/rule-improvements/${ruleId}/real-sample`);
      return json(route, 200, sample);
    }
    const convertCandidateMatch = path.match(/^\/feedback\/rule-improvements\/([^/]+)\/rule-candidate$/);
    if (convertCandidateMatch && method === "POST") {
      const ruleId = decodeURIComponent(convertCandidateMatch[1]);
      const candidate: RuleCandidateItem = {
        candidate_id: `cand-feedback-${state.candidates.length + 1}`,
        rule_id: ruleId,
        title: "反馈沉淀候选",
        action: "review",
        priority: "medium",
        recommendation: "请进入迭代控制台完成隔离评估。",
        examples: [],
        example_fingerprints: [],
        source_refs: [],
        status: "open",
        source: "manual",
        created_at: "2026-10-27T04:30:00Z",
      };
      state.candidates = [candidate, ...state.candidates];
      mutation(`feedback/rule-improvements/${ruleId}/rule-candidate`);
      return json(route, 200, candidate);
    }

    if (path === "/iterations" && method === "GET") return json(route, 200, state.iterations);
    if (path === "/iterations" && method === "POST") {
      return json(route, 200, state.iterationDetail);
    }
    const iterationMatch = path.match(/^\/iterations\/([^/]+)$/);
    if (iterationMatch && method === "GET") {
      const iterationId = decodeURIComponent(iterationMatch[1]);
      return json(route, 200, { ...state.iterationDetail, iteration_id: iterationId });
    }
    if (iterationMatch && method === "DELETE") {
      state.iterations = state.iterations.filter((item) => item.iteration_id !== iterationMatch[1]);
      mutation("iterations");
      return route.fulfill({ status: 204, body: "" });
    }

    state.unhandled.push(`${method} ${path}`);
    return json(route, 501, { detail: `unhandled visual fixture: ${method} ${path}` });
  });
  return state;
}

/** Freezes wall-clock time and motion before navigation. */
export async function prepareVisualPage(page: Page) {
  await page.clock.setFixedTime(new Date("2026-10-27T04:30:00.000Z"));
  await page.emulateMedia({ reducedMotion: "reduce", colorScheme: "light" });
}

/** Waits for the app shell (or login view), fonts and the route-specific ready selector. */
export async function waitForSettledPage(page: Page, readySelector: string) {
  await page.locator(".app-shell-layout, .login-page").first().waitFor();
  await page.locator(readySelector).first().waitFor();
  await page.evaluate(async () => {
    await document.fonts.ready;
    window.scrollTo(0, 0);
  });
  await page.mouse.move(0, 0);
  await page.waitForTimeout(200);
}

export function expectNoUnhandledApiRequests(state: VisualApiState) {
  expect(state.unhandled, `unhandled API calls: ${state.unhandled.join(", ")}`).toEqual([]);
}

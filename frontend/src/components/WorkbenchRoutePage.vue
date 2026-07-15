<template>
  <template v-if="report">
    <SummaryBand :report="report" />
    <section class="review-layout" aria-label="审查工作台">
      <DocumentPane
        :report="report"
        :clause-risk="clauseRisk"
        :active-finding-id="activeFindingId"
        :focus-token="focusToken"
        :risk-filter="riskFilter"
        :status-filter="statusFilter"
        @select-finding="$emit('select-finding', $event)"
        @set-status="(findingId, status) => $emit('set-status', findingId, status)"
        @modify-clause="(findingId, clauseId, text, complete) => $emit('modify-clause', findingId, clauseId, text, complete)"
      />
      <FindingsPane
        :risk-filter="riskFilter"
        :status-filter="statusFilter"
        :active-finding-id="activeFindingId"
        :findings="findings"
        :clauses="report.clauses"
        :total-findings="totalFindings"
        @update:risk-filter="$emit('update:riskFilter', $event)"
        @update:status-filter="$emit('update:statusFilter', $event)"
        @select-finding="$emit('select-finding', $event)"
        @set-status="(findingId, status) => $emit('set-status', findingId, status)"
        @modify-clause="(findingId, clauseId, text, complete) => $emit('modify-clause', findingId, clauseId, text, complete)"
        @add-finding="(payload, complete) => $emit('add-finding', payload, complete)"
      />
    </section>
    <TracePanel :trace="report.trace" />
  </template>

  <UploadReviewPage
    v-else
    :key="uploadSessionKey"
    :review-perspective="reviewPerspective"
    :selected-file-name="selectedFileName"
    :can-review="canReview"
    :busy="busy"
    :job="job"
    @update:review-perspective="$emit('update:reviewPerspective', $event)"
    @file-selected="$emit('file-selected', $event)"
    @run-review="$emit('run-review')"
    @submit-job="$emit('submit-job')"
    @refresh-job="$emit('refresh-job')"
    @retry-job="$emit('retry-job')"
    @open-report="$emit('open-report', $event)"
  />
</template>

<script setup lang="ts">
import DocumentPane from "./DocumentPane.vue";
import FindingsPane from "./FindingsPane.vue";
import SummaryBand from "./SummaryBand.vue";
import TracePanel from "./TracePanel.vue";
import UploadReviewPage from "./UploadReviewPage.vue";
import type {
  Finding,
  ManualFindingPayload,
  ReviewJob,
  ReviewPerspective,
  ReviewReport,
  ReviewStatus,
  RiskLevel,
} from "../types";

defineProps<{
  report: ReviewReport | null;
  clauseRisk: Record<string, RiskLevel>;
  activeFindingId: string | null;
  focusToken: number;
  riskFilter: RiskLevel | "all";
  statusFilter: ReviewStatus | "all";
  findings: Finding[];
  totalFindings: number;
  uploadSessionKey: number;
  reviewPerspective: ReviewPerspective;
  selectedFileName: string;
  canReview: boolean;
  busy: boolean;
  job: ReviewJob | null;
}>();

defineEmits<{
  "update:riskFilter": [value: RiskLevel | "all"];
  "update:statusFilter": [value: ReviewStatus | "all"];
  "update:reviewPerspective": [value: ReviewPerspective];
  "select-finding": [findingId: string];
  "set-status": [findingId: string, status: ReviewStatus];
  "modify-clause": [
    findingId: string,
    clauseId: string,
    text: string,
    complete: (success: boolean) => void,
  ];
  "add-finding": [payload: ManualFindingPayload, complete: (success: boolean) => void];
  "file-selected": [file: File | null];
  "run-review": [];
  "submit-job": [];
  "refresh-job": [];
  "retry-job": [];
  "open-report": [reportId: string];
}>();
</script>

<template>
  <section class="page-container governance-view">
    <t-card v-if="auth.isAuthenticated && activeSection" :bordered="true">
      <t-tabs :value="activeSection" @change="onTabChange">
        <t-tab-panel
          v-for="section in visibleSections"
          :key="section"
          :value="section"
          :label="GOVERNANCE_SECTION_LABELS[section]"
        />
      </t-tabs>

      <div class="gov-tab-content">
        <RuleLibraryTab v-if="activeSection === 'library'" />
        <RuleTestTab v-else-if="activeSection === 'test'" />
        <RuleCandidatesTab v-else-if="activeSection === 'candidates'" />
        <RealSamplesTab v-else-if="activeSection === 'real-samples'" />
        <FeedbackTab v-else-if="activeSection === 'feedback'" />
        <CoverageMatrixTab v-else-if="activeSection === 'coverage'" />
        <EvaluationTab v-else-if="activeSection === 'evaluation'" />
      </div>
    </t-card>
  </section>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";
import CoverageMatrixTab from "@/components/governance/CoverageMatrixTab.vue";
import EvaluationTab from "@/components/governance/EvaluationTab.vue";
import FeedbackTab from "@/components/governance/FeedbackTab.vue";
import RealSamplesTab from "@/components/governance/RealSamplesTab.vue";
import RuleCandidatesTab from "@/components/governance/RuleCandidatesTab.vue";
import RuleLibraryTab from "@/components/governance/RuleLibraryTab.vue";
import RuleTestTab from "@/components/governance/RuleTestTab.vue";
import {
  accessibleGovernanceSections,
  GOVERNANCE_SECTION_LABELS,
  isGovernanceSection,
} from "@/router/permissions";
import { useAuthStore } from "@/stores/auth";
import type { GovernanceSection } from "@/types";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();

const visibleSections = computed(() => accessibleGovernanceSections(auth.identity));

const activeSection = computed<GovernanceSection | null>(() => {
  if (!auth.isAuthenticated || !visibleSections.value.length) return null;
  const raw = route.params.section;
  if (isGovernanceSection(raw) && visibleSections.value.includes(raw)) {
    return raw;
  }
  return visibleSections.value[0] ?? null;
});

function onTabChange(val: string | number): void {
  const next = String(val) as GovernanceSection;
  void router.push({ name: "governance", params: { section: next } });
}
</script>

<style scoped>
.governance-view :deep(.t-card__body) {
  min-width: 0;
  overflow-x: clip;
}

.gov-tab-content {
  margin-top: 16px;
}

@media (max-width: 1420px) {
  .governance-view :deep(.t-tabs__nav-item-wrapper) {
    padding-inline: 10px;
  }
}
</style>

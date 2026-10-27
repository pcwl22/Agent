/*
 * Rule candidate queue: pagination, rejection and the hand-off to the
 * iteration console. Extracted from RulesModelPage.vue unchanged.
 */
import { reactive, ref, type ComputedRef } from "vue";

import type { ApiClient } from "../../api";
import { runUiTask } from "../../asyncTask";
import { createOrReuseCandidateIteration } from "../../candidateIteration";
import {
  beginPageRequest,
  createPageRequestState,
  finishPageRequest,
  isLatestPageRequest,
  mergeUniqueById,
} from "../../cursorPagination";
import type { RuleCandidateItem } from "../../types";

const LIST_PAGE_SIZE = 50;

export function useRuleCandidates(
  client: ComputedRef<ApiClient>,
  canWrite: ComputedRef<boolean>,
  canEvaluate: ComputedRef<boolean>,
  onOpenIteration: (iterationId: string) => void,
) {
  const candidates = ref<RuleCandidateItem[]>([]);
  const hasMore = ref(false);
  const cursor = ref<string | null>(null);
  const request = reactive(createPageRequestState());
  const locallyRejectedIds = new Set<string>();
  const notice = ref("");
  const error = ref("");
  const busyId = ref<string | null>(null);

  async function loadRuleCandidates(append = false) {
    const generation = beginPageRequest(request, append);
    if (generation === null) return;
    error.value = "";
    try {
      const page = await client.value.listRuleCandidates(
        "open",
        LIST_PAGE_SIZE,
        append ? cursor.value : null,
      );
      if (!isLatestPageRequest(request, generation)) return;
      const visible = page.items.filter(
        (candidate) => candidate.status === "open"
          && !locallyRejectedIds.has(candidate.candidate_id),
      );
      candidates.value = append
        ? mergeUniqueById(candidates.value, visible, (item) => item.candidate_id)
        : visible;
      cursor.value = page.next_cursor ?? null;
      hasMore.value = page.has_more;
    } finally {
      finishPageRequest(request, generation, append);
    }
  }

  function refreshRuleCandidatesFromUi() {
    void runUiTask(
      loadRuleCandidates,
      (message) => { error.value = message; },
      "加载规则候选失败",
    );
  }

  function loadMoreRuleCandidatesFromUi() {
    void runUiTask(
      () => loadRuleCandidates(true),
      (message) => { error.value = message; },
      "加载更多规则候选失败",
    );
  }

  async function guideCandidateToIteration(candidate: RuleCandidateItem) {
    if (!canEvaluate.value) return;
    notice.value = "";
    error.value = "";
    busyId.value = candidate.candidate_id;
    try {
      const result = await createOrReuseCandidateIteration(client.value, candidate.candidate_id);
      notice.value = result.reused
        ? `已复用候选 ${candidate.candidate_id} 的迭代，正在打开控制台。`
        : `候选 ${candidate.candidate_id} 已完成隔离评估，正在打开控制台。`;
      onOpenIteration(result.run.iteration_id);
    } catch (err) {
      error.value = err instanceof Error ? err.message : "创建候选迭代失败";
    } finally {
      busyId.value = null;
    }
  }

  async function rejectCandidate(candidate: RuleCandidateItem) {
    if (!canWrite.value) return;
    notice.value = "";
    error.value = "";
    busyId.value = candidate.candidate_id;
    try {
      const result = await client.value.rejectRuleCandidate(candidate.candidate_id);
      if (result.candidate.status !== "rejected") {
        throw new Error("后端未确认候选已驳回，请刷新后重试");
      }
      locallyRejectedIds.add(candidate.candidate_id);
      candidates.value = candidates.value.filter(
        (item) => item.candidate_id !== candidate.candidate_id,
      );
      notice.value = result.message;
      await loadRuleCandidates();
    } catch (err) {
      error.value = err instanceof Error ? err.message : "驳回规则候选失败";
    } finally {
      busyId.value = null;
    }
  }

  return {
    ruleCandidates: candidates,
    ruleCandidatesHasMore: hasMore,
    ruleCandidatesRequest: request,
    candidateNotice: notice,
    candidateError: error,
    candidateBusyId: busyId,
    loadRuleCandidates,
    refreshRuleCandidatesFromUi,
    loadMoreRuleCandidatesFromUi,
    guideCandidateToIteration,
    rejectCandidate,
  };
}

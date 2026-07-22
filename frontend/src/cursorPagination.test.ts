import { describe, expect, it } from "vitest";

import {
  beginPageRequest,
  createPageRequestState,
  finishPageRequest,
  isLatestPageRequest,
  mergeUniqueById,
} from "./cursorPagination";

describe("cursor pagination coordination", () => {
  it("blocks duplicate load-more requests", () => {
    const state = createPageRequestState();

    const first = beginPageRequest(state, true);

    expect(first).toBe(1);
    expect(beginPageRequest(state, true)).toBeNull();
    finishPageRequest(state, first!, true);
    expect(beginPageRequest(state, true)).toBe(2);
  });

  it("invalidates an older response when refresh starts", () => {
    const state = createPageRequestState();
    const loadMore = beginPageRequest(state, true)!;
    const refresh = beginPageRequest(state, false)!;

    expect(isLatestPageRequest(state, loadMore)).toBe(false);
    expect(isLatestPageRequest(state, refresh)).toBe(true);
    finishPageRequest(state, loadMore, true);
    expect(state.refreshing).toBe(true);
    finishPageRequest(state, refresh, false);
    expect(state.refreshing).toBe(false);
  });

  it("deduplicates appended rows by stable identity", () => {
    const merged = mergeUniqueById(
      [{ id: "a", value: 1 }, { id: "b", value: 1 }],
      [{ id: "b", value: 2 }, { id: "c", value: 1 }],
      (item) => item.id,
    );

    expect(merged).toEqual([
      { id: "a", value: 1 },
      { id: "b", value: 2 },
      { id: "c", value: 1 },
    ]);
  });
});

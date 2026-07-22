export interface PageRequestState {
  generation: number;
  loadingMore: boolean;
  refreshing: boolean;
}

export function createPageRequestState(): PageRequestState {
  return { generation: 0, loadingMore: false, refreshing: false };
}

export function beginPageRequest(state: PageRequestState, append: boolean): number | null {
  if (append && (state.loadingMore || state.refreshing)) return null;
  state.generation += 1;
  if (append) state.loadingMore = true;
  else state.refreshing = true;
  return state.generation;
}

export function isLatestPageRequest(state: PageRequestState, generation: number): boolean {
  return state.generation === generation;
}

export function finishPageRequest(
  state: PageRequestState,
  generation: number,
  append: boolean,
): void {
  if (append) state.loadingMore = false;
  else if (state.generation === generation) state.refreshing = false;
}

export function mergeUniqueById<T>(
  existing: T[],
  incoming: T[],
  identity: (item: T) => string,
): T[] {
  const merged = new Map(existing.map((item) => [identity(item), item]));
  incoming.forEach((item) => merged.set(identity(item), item));
  return [...merged.values()];
}

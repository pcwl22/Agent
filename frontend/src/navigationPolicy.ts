export interface MenuNavigationPlan {
  changed: boolean;
  clearError: boolean;
  refreshReports: boolean;
}

export function planMenuNavigation<T extends string>(current: T, next: T): MenuNavigationPlan {
  const changed = current !== next;
  return {
    changed,
    clearError: changed,
    refreshReports: changed && next === "reports",
  };
}

export interface NavigationScope {
  current(): number;
  advance(): number;
  accepts(token: number): boolean;
}

export function createNavigationScope(): NavigationScope {
  let revision = 0;
  return {
    current: () => revision,
    advance: () => {
      revision += 1;
      return revision;
    },
    accepts: (token) => token === revision,
  };
}

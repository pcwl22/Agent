import type { AuthMeResponse, SidebarMenuKey } from "./types";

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

const MENU_ORDER: SidebarMenuKey[] = [
  "workbench",
  "reports",
  "contracts",
  "rules-library",
  "rules-test",
  "rules-candidates",
  "rules-real-samples",
  "rules-feedback",
  "rules-coverage",
  "rules-evaluation",
  "iterations",
  "settings",
];

export function canAccessMenu(identity: AuthMeResponse | null, menu: SidebarMenuKey): boolean {
  if (menu === "settings") return true;
  const capabilities = identity?.capabilities;
  if (!capabilities) return false;
  if (menu === "workbench" || menu === "reports" || menu === "contracts") return capabilities.contract_review;
  if (menu === "rules-library") return capabilities.rules_read;
  if (menu === "rules-test") return capabilities.rules_test;
  if (menu === "rules-coverage") return capabilities.evaluation_read && capabilities.rules_read;
  if (["rules-candidates", "rules-real-samples", "rules-feedback", "rules-evaluation"].includes(menu)) {
    return capabilities.evaluation_read;
  }
  if (menu === "iterations") return capabilities.iteration_read;
  return false;
}

export function visibleMenus(identity: AuthMeResponse | null): SidebarMenuKey[] {
  return MENU_ORDER.filter((menu) => canAccessMenu(identity, menu));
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

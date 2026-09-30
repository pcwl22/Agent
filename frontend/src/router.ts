/*
 * frontend/src/router.ts
 * Hash-mode router: the URL is the single source of truth for sidebar navigation.
 * App.vue keeps rendering pages through its own v-if chain, so every route uses a
 * no-op component and menuForRoute/routeForMenu translate between routes and menus.
 */

import {
  createRouter,
  createWebHashHistory,
  type RouteRecordRaw,
  type Router,
  type RouterHistory,
} from "vue-router";
import type { SidebarMenuKey } from "./types";
import IterationsConsolePage from "./components/IterationsConsolePage.vue";
import ReportsArchivePage from "./components/ReportsArchivePage.vue";
import RulesModelPage from "./components/RulesModelPage.vue";
import SystemSettingsPage from "./components/SystemSettingsPage.vue";
import WorkbenchRoutePage from "./components/WorkbenchRoutePage.vue";
import ContractsPage from "./components/ContractsPage.vue";

export const RULES_SECTIONS = [
  "library",
  "test",
  "candidates",
  "real-samples",
  "feedback",
  "coverage",
  "evaluation",
] as const;

export type RulesSection = (typeof RULES_SECTIONS)[number];

const RULES_MENU_PREFIX = "rules-";
const PLAIN_MENU_KEYS = new Set<SidebarMenuKey>(["workbench", "reports", "contracts", "iterations", "settings"]);

export const routes: RouteRecordRaw[] = [
  { path: "/", name: "workbench", component: WorkbenchRoutePage },
  { path: "/reports", name: "reports", component: ReportsArchivePage },
  { path: "/contracts/:taskId?", name: "contracts", component: ContractsPage },
  { path: `/rules/:section(${RULES_SECTIONS.join("|")})`, name: "rules", component: RulesModelPage },
  { path: "/iterations", name: "iterations", component: IterationsConsolePage },
  { path: "/settings", name: "settings", component: SystemSettingsPage },
  { path: "/:pathMatch(.*)*", redirect: "/" },
];

/** Minimal route shape so the mapping stays a pure, easily testable function. */
export interface MenuRouteLike {
  name?: unknown;
  params?: Record<string, string | string[] | undefined>;
}

export function menuForRoute(route: MenuRouteLike): SidebarMenuKey {
  if (route.name === "rules") {
    const raw = route.params?.section;
    const section = Array.isArray(raw) ? raw[0] : raw;
    if (typeof section === "string" && (RULES_SECTIONS as readonly string[]).includes(section)) {
      return `${RULES_MENU_PREFIX}${section}` as SidebarMenuKey;
    }
    return "workbench";
  }
  if (typeof route.name === "string" && PLAIN_MENU_KEYS.has(route.name as SidebarMenuKey)) {
    return route.name as SidebarMenuKey;
  }
  return "workbench";
}

export function routeForMenu(menu: SidebarMenuKey): string {
  if (menu === "workbench") return "/";
  if (menu.startsWith(RULES_MENU_PREFIX)) return `/rules/${menu.slice(RULES_MENU_PREFIX.length)}`;
  return `/${menu}`;
}

export function createAppRouter(history: RouterHistory = createWebHashHistory()): Router {
  return createRouter({ history, routes });
}

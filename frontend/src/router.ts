/*
 * frontend/src/router.ts
 * Hash-mode router: the URL is the single source of truth for sidebar navigation.
 * App.vue keeps rendering pages through its own v-if chain, so every route uses a
 * no-op component and menuForRoute/routeForMenu translate between routes and menus.
 */

import { defineComponent } from "vue";
import {
  createRouter,
  createWebHashHistory,
  type RouteRecordRaw,
  type Router,
  type RouterHistory,
} from "vue-router";
import type { SidebarMenuKey } from "./types";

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
const PLAIN_MENU_KEYS = new Set<SidebarMenuKey>(["workbench", "reports", "iterations", "settings"]);

/** Never rendered: App.vue keeps its own v-if page chain instead of <RouterView>. */
const routeStub = defineComponent({ name: "RouteStub", render: () => null });

export const routes: RouteRecordRaw[] = [
  { path: "/", name: "workbench", component: routeStub },
  { path: "/reports", name: "reports", component: routeStub },
  { path: `/rules/:section(${RULES_SECTIONS.join("|")})`, name: "rules", component: routeStub },
  { path: "/iterations", name: "iterations", component: routeStub },
  { path: "/settings", name: "settings", component: routeStub },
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

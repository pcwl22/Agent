import {
  createRouter,
  createWebHistory,
  type RouteRecordRaw,
  type Router,
  type RouterHistory,
} from "vue-router";
import { useAuthStore } from "@/stores/auth";
import type { AppNavKey } from "@/types";
import {
  accessibleGovernanceSections,
  canAccessNavKey,
  defaultRouteForIdentity,
  GOVERNANCE_SECTIONS,
  isGovernanceSection,
} from "./permissions";

const AppShell = () => import("@/layouts/AppShell.vue");
const LoginView = () => import("@/views/LoginView.vue");
const WorkbenchView = () => import("@/views/WorkbenchView.vue");
const ContractsView = () => import("@/views/ContractsView.vue");
const ReportsView = () => import("@/views/ReportsView.vue");
const GovernanceView = () => import("@/views/GovernanceView.vue");
const IterationsView = () => import("@/views/IterationsView.vue");
const SettingsView = () => import("@/views/SettingsView.vue");

export const routes: RouteRecordRaw[] = [
  {
    path: "/login",
    name: "login",
    component: LoginView,
    meta: { requiresAuth: false, title: "登录" },
  },
  {
    path: "/",
    component: AppShell,
    children: [
      { path: "", redirect: { name: "workbench" } },
      {
        path: "workbench/:reportId?",
        name: "workbench",
        component: WorkbenchView,
        meta: { navKey: "workbench", title: "审查工作台", requiresAuth: true },
      },
      {
        path: "contracts/:taskId?",
        name: "contracts",
        component: ContractsView,
        meta: { navKey: "contracts", title: "合同与任务", requiresAuth: true },
      },
      {
        path: "reports",
        name: "reports",
        component: ReportsView,
        meta: { navKey: "reports", title: "报告归档", requiresAuth: true },
      },
      {
        path: "governance",
        redirect: { name: "governance", params: { section: "library" } },
      },
      {
        path: `governance/:section(${GOVERNANCE_SECTIONS.join("|")})`,
        name: "governance",
        component: GovernanceView,
        meta: { navKey: "governance", title: "规则治理中心", requiresAuth: true },
      },
      {
        path: "iterations/:iterationId?",
        name: "iterations",
        component: IterationsView,
        meta: { navKey: "iterations", title: "迭代控制台", requiresAuth: true },
      },
      {
        path: "settings",
        name: "settings",
        component: SettingsView,
        meta: { navKey: "settings", title: "系统设置", requiresAuth: false },
      },
    ],
  },
  {
    path: "/:pathMatch(.*)*",
    redirect: () => ({ name: "workbench" }),
  },
];

export interface GuardRouteLike {
  name?: unknown;
  meta: Record<string, unknown>;
  params: Record<string, unknown>;
  fullPath: string;
}

export function resolveNavAccessGuard(to: GuardRouteLike) {
  const auth = useAuthStore();
  const requiresAuth = to.meta.requiresAuth !== false;

  if (to.name === "login") {
    if (auth.isAuthenticated) {
      return defaultRouteForIdentity(auth.identity);
    }
    return true;
  }

  if (requiresAuth && !auth.isAuthenticated) {
    return {
      name: "login",
      query: to.fullPath && to.fullPath !== "/workbench" ? { redirect: to.fullPath } : undefined,
    };
  }

  if (auth.isAuthenticated && to.meta.navKey) {
    const navKey = to.meta.navKey as AppNavKey;
    const rawSection = to.params.section;
    const section = isGovernanceSection(rawSection) ? rawSection : undefined;

    if (!canAccessNavKey(auth.identity, navKey, section)) {
      if (navKey === "governance") {
        const available = accessibleGovernanceSections(auth.identity);
        if (available.length) {
          return { name: "governance", params: { section: available[0] } };
        }
      }
      return defaultRouteForIdentity(auth.identity);
    }
  }

  return true;
}

export function createAppRouter(history: RouterHistory = createWebHistory()): Router {
  const router = createRouter({ history, routes });

  router.beforeEach(async (to) => {
    const auth = useAuthStore();
    await auth.ensureInitialized();
    return resolveNavAccessGuard(to);
  });

  return router;
}

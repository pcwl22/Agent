import { beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createPinia, setActivePinia } from "pinia";
import { useAuthStore } from "@/stores/auth";
import type { AuthMeResponse } from "@/types";
import { createAppRouter, resolveNavAccessGuard } from "./index";
import {
  accessibleGovernanceSections,
  canAccessNavKey,
  canDeleteReport,
  defaultRouteForIdentity,
  visibleNavKeys,
} from "./permissions";

const StubView = { template: "<div />" };
vi.mock("@/layouts/AppShell.vue", () => ({ default: { template: "<RouterView />" } }));
vi.mock("@/views/LoginView.vue", () => ({ default: StubView }));
vi.mock("@/views/WorkbenchView.vue", () => ({ default: StubView }));
vi.mock("@/views/ContractsView.vue", () => ({ default: StubView }));
vi.mock("@/views/ReportsView.vue", () => ({ default: StubView }));
vi.mock("@/views/GovernanceView.vue", () => ({ default: StubView }));
vi.mock("@/views/IterationsView.vue", () => ({ default: StubView }));
vi.mock("@/views/SettingsView.vue", () => ({ default: StubView }));

const makerIdentity: AuthMeResponse = {
  schema_version: 1,
  actor_id: "contract-maker-1",
  tenant_id: "default",
  credential_id: "u1",
  auth_method: "session",
  local_development: false,
  roles: ["contract_reviewer", "rule_proposer"],
  scopes: ["contract:review", "rules:read", "evaluation:read"],
  capabilities: {
    contract_review: true,
    evaluation_read: true,
    evaluation_write: true,
    evaluation_verify: false,
    rules_read: true,
    rules_test: true,
    rules_break_glass: false,
    rules_version_write: false,
    iteration_evaluate: true,
    iteration_read: true,
    iteration_deploy: false,
    iteration_approve: false,
    iteration_rollback: false,
    audit_read: false,
  },
};

const checkerIdentity: AuthMeResponse = {
  ...makerIdentity,
  actor_id: "evaluation-checker-1",
  roles: ["evaluation_curator"],
  capabilities: {
    ...makerIdentity.capabilities,
    contract_review: false,
    rules_read: false,
    rules_test: false,
    evaluation_read: true,
    evaluation_verify: true,
    iteration_read: true,
  },
};

describe("router & RBAC navigation permissions", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it("filters sidebar nav keys and governance tabs by capabilities", () => {
    expect(visibleNavKeys(makerIdentity)).toEqual([
      "workbench",
      "contracts",
      "reports",
      "governance",
      "iterations",
      "settings",
    ]);
    expect(visibleNavKeys(checkerIdentity)).toEqual(["governance", "iterations", "settings"]);
    expect(accessibleGovernanceSections(checkerIdentity)).toEqual([
      "candidates",
      "real-samples",
      "feedback",
      "evaluation",
    ]);
    expect(canAccessNavKey(checkerIdentity, "workbench")).toBe(false);
    expect(defaultRouteForIdentity(checkerIdentity)).toEqual({
      name: "governance",
      params: { section: "candidates" },
    });
  });

  it("redirects unauthenticated users to /login and restores target redirect", async () => {
    const auth = useAuthStore();
    auth.initialized = true;
    auth.identity = null;
    vi.spyOn(auth, "ensureInitialized").mockResolvedValue();

    const router = createAppRouter(createMemoryHistory());
    await router.push("/reports");
    expect(router.currentRoute.value.name).toBe("login");
    expect(router.currentRoute.value.query.redirect).toBe("/reports");
  });

  it("redirects authenticated users away from /login and enforces RBAC", async () => {
    const auth = useAuthStore();
    auth.initialized = true;
    auth.identity = checkerIdentity;
    vi.spyOn(auth, "ensureInitialized").mockResolvedValue();

    const router = createAppRouter(createMemoryHistory());
    await router.push("/login");
    expect(router.currentRoute.value.fullPath).toBe("/governance/candidates");

    const guardRes = resolveNavAccessGuard(router.resolve("/workbench"));
    expect(guardRes).toEqual({
      name: "governance",
      params: { section: "candidates" },
    });

    await router.push("/contracts/task-99");
    expect(router.currentRoute.value.fullPath).toBe("/governance/candidates");
  });

  it("resolves deep links accurately for authorized users", async () => {
    const auth = useAuthStore();
    auth.initialized = true;
    auth.identity = makerIdentity;
    vi.spyOn(auth, "ensureInitialized").mockResolvedValue();

    const router = createAppRouter(createMemoryHistory());
    await router.push("/workbench/rep-123");
    expect(router.currentRoute.value.name).toBe("workbench");
    expect(router.currentRoute.value.params.reportId).toBe("rep-123");

    await router.push("/contracts/task-456");
    expect(router.currentRoute.value.name).toBe("contracts");
    expect(router.currentRoute.value.params.taskId).toBe("task-456");

    await router.push("/unknown/path");
    expect(router.currentRoute.value.name).toBe("workbench");
  });

  it("gates report deletion by reports:delete scope or local development mode", () => {
    expect(canDeleteReport(null)).toBe(false);
    expect(canDeleteReport(makerIdentity)).toBe(false);
    expect(canDeleteReport({ ...makerIdentity, scopes: ["contract:review", "reports:delete"] })).toBe(true);
    expect(canDeleteReport({ ...makerIdentity, scopes: ["*"] })).toBe(true);
    expect(canDeleteReport({ ...makerIdentity, local_development: true })).toBe(true);
  });
});

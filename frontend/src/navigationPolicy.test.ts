import { describe, expect, it } from "vitest";

import { canAccessMenu, createNavigationScope, planMenuNavigation, visibleMenus } from "./navigationPolicy";
import type { AuthMeResponse } from "./types";

function identity(capabilities: Partial<AuthMeResponse["capabilities"]>): AuthMeResponse {
  return {
    schema_version: 1,
    actor_id: "operator",
    tenant_id: "tenant-a",
    credential_id: "credential-a",
    auth_method: "hashed_api_key",
    local_development: false,
    roles: [],
    scopes: [],
    capabilities: {
      contract_review: false,
      evaluation_read: false,
      evaluation_write: false,
      evaluation_verify: false,
      rules_read: false,
      rules_test: false,
      rules_break_glass: false,
      rules_version_write: false,
      iteration_evaluate: false,
      iteration_read: false,
      iteration_deploy: false,
      iteration_approve: false,
      iteration_rollback: false,
      audit_read: false,
      ...capabilities,
    },
  };
}

describe("planMenuNavigation", () => {
  it("refreshes reports when entering the archive from another menu", () => {
    expect(planMenuNavigation("workbench", "reports")).toEqual({
      changed: true,
      clearError: true,
      refreshReports: true,
    });
  });

  it("does not issue another automatic refresh for the active archive menu", () => {
    expect(planMenuNavigation("reports", "reports")).toEqual({
      changed: false,
      clearError: false,
      refreshReports: false,
    });
  });

  it("clears errors without refreshing reports for ordinary page changes", () => {
    expect(planMenuNavigation("workbench", "rules-real-samples")).toEqual({
      changed: true,
      clearError: true,
      refreshReports: false,
    });
  });
});

describe("navigation scope", () => {
  it("rejects an async error from the page that was left", () => {
    const scope = createNavigationScope();
    const downloadScope = scope.current();

    scope.advance();

    expect(scope.accepts(downloadScope)).toBe(false);
    expect(scope.accepts(scope.current())).toBe(true);
  });
});

describe("capability navigation", () => {
  it("shows only pages backed by the authenticated capabilities", () => {
    const menus = visibleMenus(identity({ evaluation_read: true, iteration_read: true }));

    expect(menus).toContain("rules-real-samples");
    expect(menus).toContain("iterations");
    expect(menus).not.toContain("workbench");
    expect(menus).not.toContain("contracts");
    expect(menus).not.toContain("rules-library");
    expect(menus).toContain("settings");
  });

  it("fails closed while identity is unavailable", () => {
    expect(visibleMenus(null)).toEqual(["settings"]);
    expect(canAccessMenu(null, "reports")).toBe(false);
    expect(canAccessMenu(null, "settings")).toBe(true);
  });

  it("permits the contract task page for reviewers", () => {
    expect(canAccessMenu(identity({ contract_review: true }), "contracts")).toBe(true);
    expect(canAccessMenu(null, "contracts")).toBe(false);
  });
});

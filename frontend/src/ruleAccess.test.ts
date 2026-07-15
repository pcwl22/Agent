import { describe, expect, it } from "vitest";

import { resolveRuleAccess } from "./ruleAccess";
import type { AuthMeResponse } from "./types";

function actor(overrides: Partial<AuthMeResponse> = {}): AuthMeResponse {
  return {
    schema_version: 1,
    actor_id: "reviewer-1",
    tenant_id: "tenant-a",
    credential_id: "credential-a",
    auth_method: "hashed_api_key",
    local_development: false,
    roles: ["contract_reviewer"],
    scopes: [],
    capabilities: {
      contract_review: false,
      evaluation_read: false,
      evaluation_write: false,
      evaluation_verify: false,
      rules_read: true,
      rules_test: true,
      rules_break_glass: false,
      rules_version_write: false,
      iteration_evaluate: false,
      iteration_read: false,
      iteration_deploy: false,
      iteration_approve: false,
      iteration_rollback: false,
      audit_read: false,
    },
    ...overrides,
  };
}

describe("resolveRuleAccess", () => {
  it("fails closed while identity is unavailable", () => {
    expect(resolveRuleAccess(null, false)).toMatchObject({
      canDirectEdit: false,
      canSaveVersion: false,
      canEvaluateCandidate: false,
    });
  });

  it("keeps enterprise break-glass edits disarmed by default", () => {
    const identity = actor({
      roles: ["system_admin"],
      scopes: ["rules:break_glass", "rules:version:write"],
      capabilities: {
        ...actor().capabilities,
        rules_break_glass: true,
        rules_version_write: true,
      },
    });

    expect(resolveRuleAccess(identity, false)).toMatchObject({
      breakGlassAvailable: true,
      canDirectEdit: false,
      canSaveVersion: true,
    });
    expect(resolveRuleAccess(identity, true).canDirectEdit).toBe(true);
  });

  it("preserves direct editing in explicit local development mode", () => {
    const access = resolveRuleAccess(actor({
      actor_id: "local-development",
      auth_method: "development_auth_disabled",
      local_development: true,
      roles: ["system_admin"],
      scopes: ["*"],
      capabilities: {
        ...actor().capabilities,
        rules_break_glass: true,
        rules_version_write: true,
        iteration_evaluate: true,
      },
    }), false);

    expect(access).toMatchObject({
      localDevelopment: true,
      canDirectEdit: true,
      canSaveVersion: true,
      canEvaluateCandidate: true,
    });
  });

  it("fails closed when a malformed local identity omits break-glass capability", () => {
    const access = resolveRuleAccess(actor({
      local_development: true,
      auth_method: "development_auth_disabled",
    }), false);

    expect(access.localDevelopment).toBe(true);
    expect(access.canDirectEdit).toBe(false);
  });

  it("uses server-computed capabilities instead of inferring from role names", () => {
    const access = resolveRuleAccess(actor({
      roles: ["system_admin"],
      scopes: ["rules:break_glass"],
    }), true);

    expect(access.breakGlassAvailable).toBe(false);
    expect(access.canDirectEdit).toBe(false);
  });
});

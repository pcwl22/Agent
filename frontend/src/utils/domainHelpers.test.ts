import { describe, expect, it } from "vitest";
import { DEMO_CONTRACT_PRESETS, createPresetContractFile } from "./demoContracts";
import { filterRealSampleRules } from "./realSampleRulePicker";
import { resolveRuleAccess } from "./ruleAccess";
import { readablePolicy, resolveAuthPresentation, uploadLimitLabel } from "./systemSettings";
import type { AuthMeResponse, HealthResponse, RuleItem } from "@/types";

describe("demoContracts, ruleAccess, realSampleRulePicker & systemSettings", () => {
  it("provides valid demo presets and File builder", async () => {
    expect(DEMO_CONTRACT_PRESETS).toHaveLength(3);
    const file = createPresetContractFile(DEMO_CONTRACT_PRESETS[0]);
    expect(file.name).toBe("payment_penalty_contract.txt");
    expect(await file.text()).toContain("软件订阅服务协议");
  });

  it("resolves rule editing access accurately across local dev & break-glass", () => {
    expect(resolveRuleAccess(null, true).canDirectEdit).toBe(false);
    const prodAdmin: AuthMeResponse = {
      schema_version: 1,
      actor_id: "admin",
      tenant_id: "t1",
      credential_id: "c1",
      auth_method: "session",
      local_development: false,
      roles: ["system_admin"],
      scopes: ["*"],
      capabilities: {
        contract_review: true,
        evaluation_read: true,
        evaluation_write: true,
        evaluation_verify: true,
        rules_read: true,
        rules_test: true,
        rules_break_glass: true,
        rules_version_write: true,
        iteration_evaluate: true,
        iteration_read: true,
        iteration_deploy: true,
        iteration_approve: true,
        iteration_rollback: true,
        audit_read: true,
      },
    };
    expect(resolveRuleAccess(prodAdmin, false).canDirectEdit).toBe(false);
    expect(resolveRuleAccess(prodAdmin, true).canDirectEdit).toBe(true);
    expect(resolveRuleAccess({ ...prodAdmin, local_development: true }, false).canDirectEdit).toBe(true);
  });

  it("filters rules case-insensitively by name, id, reference, and risk", () => {
    const rules = [
      { id: "R-PAY", display_id: "付款周期", name: "付款周期过长", reference: "财务制度", risk_level: "high" },
      { id: "R-IP", display_id: "IP", name: "知识产权归属", reference: "法务指引", risk_level: "medium" },
    ] as RuleItem[];
    expect(filterRealSampleRules(rules, " 付款 ").map((r) => r.id)).toEqual(["R-PAY"]);
    expect(filterRealSampleRules(rules, "medium").map((r) => r.id)).toEqual(["R-IP"]);
    expect(filterRealSampleRules(rules, "")).toHaveLength(2);
  });

  it("formats policies and resolves auth status safely", () => {
    expect(readablePolicy("postgresql_rls_from_actor_context")).toBe("PostgreSQL 行级租户隔离");
    expect(uploadLimitLabel(10)).toBe("10 MB");
    expect(uploadLimitLabel(undefined)).toBe("待检测");
    expect(resolveAuthPresentation(null, null).statusText).toBe("认证状态未知");
    const devHealth = { auth_enabled: false } as HealthResponse;
    expect(resolveAuthPresentation(devHealth, null).description).toContain("接口无需登录");
  });
});

import { describe, expect, it } from "vitest";

import { readablePolicy, uploadLimitLabel } from "./systemSettings";

describe("system settings presentation", () => {
  it("maps backend policy identifiers to operator-facing Chinese labels", () => {
    expect(readablePolicy("postgresql_rls_from_actor_context")).toBe("PostgreSQL 行级租户隔离");
    expect(readablePolicy("tenant_hash_chain_append_only")).toBe("租户级哈希链追加审计");
    expect(readablePolicy("allow_raw")).toBe("允许发送合同原文");
  });

  it("formats the effective upload limit reported by the backend", () => {
    expect(uploadLimitLabel(27)).toBe("27 MB");
    expect(uploadLimitLabel(undefined)).toBe("待检测");
  });
});

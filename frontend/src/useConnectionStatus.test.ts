import { describe, expect, it } from "vitest";
import { ref } from "vue";

import { useConnectionStatus } from "./useConnectionStatus";
import type { AuthMeResponse, HealthResponse, SecurityPolicy } from "./types";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

const healthy = (store: string): HealthResponse => ({
  status: "ok",
  llm_enabled: false,
  auth_enabled: false,
  persistent_store: store,
  iteration_auto_promote_enabled: false,
  max_upload_mb: 10,
  rule_count: 40,
  rules_ready: true,
});

const policy = (tenantIsolation: string): SecurityPolicy => ({
  auth_enabled: false,
  tenant_isolation: tenantIsolation,
  data_redaction: "redacted",
  retention_policy: "operator_delete",
  audit_logging: "append_only",
  external_llm_processing: "deny",
});

const identity = (actorId: string): AuthMeResponse => ({
  schema_version: 1,
  actor_id: actorId,
  tenant_id: "tenant-a",
  credential_id: `credential-${actorId}`,
  auth_method: "session",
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
});

describe("useConnectionStatus", () => {
  it("invalidates verified state immediately when API address changes", async () => {
    const apiBase = ref("http://api-a");
    const status = useConnectionStatus(apiBase, () => ({
      health: async () => healthy("postgresql"),
      securityPolicy: async () => policy("tenant-a"),
      authMe: async () => identity("actor-a"),
    }));

    await status.refreshHealth();
    expect(status.health.value?.persistent_store).toBe("postgresql");
    expect(status.identity.value?.actor_id).toBe("actor-a");

    apiBase.value = "http://api-b";
    expect(status.health.value).toBeNull();
    expect(status.securityPolicy.value).toBeNull();
    expect(status.identity.value).toBeNull();

    await status.refreshHealth();
    expect(status.health.value?.persistent_store).toBe("postgresql");
  });

  it("ignores stale responses after configuration changes", async () => {
    const apiBase = ref("http://api-a");
    const oldHealth = deferred<HealthResponse>();
    const oldPolicy = deferred<SecurityPolicy>();
    const oldIdentity = deferred<AuthMeResponse>();
    const status = useConnectionStatus(apiBase, () => ({
      health: () => oldHealth.promise,
      securityPolicy: () => oldPolicy.promise,
      authMe: () => oldIdentity.promise,
    }));

    const pending = status.refreshHealth();
    apiBase.value = "http://api-b";
    oldHealth.resolve(healthy("stale-store"));
    oldPolicy.resolve(policy("stale-tenant"));
    oldIdentity.resolve(identity("stale-actor"));
    await pending;

    expect(status.health.value).toBeNull();
    expect(status.securityPolicy.value).toBeNull();
    expect(status.identity.value).toBeNull();
  });

  it("keeps successful health when security policy fails", async () => {
    const apiBase = ref("http://api");
    const status = useConnectionStatus(apiBase, () => ({
      health: async () => healthy("postgresql"),
      securityPolicy: async () => {
        throw new Error("policy unavailable");
      },
      authMe: async () => identity("actor-a"),
    }));

    await status.refreshHealth();

    expect(status.health.value?.rules_ready).toBe(true);
    expect(status.securityPolicy.value).toBeNull();
    expect(status.identity.value?.actor_id).toBe("actor-a");
  });

  it("fails closed when identity lookup is unauthorized", async () => {
    const apiBase = ref("http://api");
    const status = useConnectionStatus(apiBase, () => ({
      health: async () => healthy("postgresql"),
      securityPolicy: async () => policy("tenant-a"),
      authMe: async () => {
        throw new Error("unauthorized");
      },
    }));

    await status.refreshHealth();

    expect(status.health.value?.rules_ready).toBe(true);
    expect(status.identity.value).toBeNull();
  });

  it("exposes authentication failures instead of a silent disconnected state", async () => {
    const apiBase = ref("http://api");
    const status = useConnectionStatus(apiBase, () => ({
      health: async () => {
        throw new Error("未登录或登录已过期");
      },
      securityPolicy: async () => policy("tenant-a"),
      authMe: async () => identity("actor-a"),
    }));

    await status.refreshHealth();

    expect(status.error.value).toBe("未登录或登录已过期");
  });
});

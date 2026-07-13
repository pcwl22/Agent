import { ref, watch, type Ref } from "vue";

import type { AuthMeResponse, HealthResponse, SecurityPolicy } from "./types";

export interface ConnectionStatusClient {
  health(): Promise<HealthResponse>;
  securityPolicy(): Promise<SecurityPolicy>;
  authMe(): Promise<AuthMeResponse>;
}

export type ConnectionStatusClientFactory = (
  apiBase: string,
  apiKey: string,
) => ConnectionStatusClient;

export function useConnectionStatus(
  apiBase: Ref<string>,
  apiKey: Ref<string>,
  clientFactory: ConnectionStatusClientFactory,
) {
  const health = ref<HealthResponse | null>(null);
  const securityPolicy = ref<SecurityPolicy | null>(null);
  const identity = ref<AuthMeResponse | null>(null);
  let revision = 0;

  watch(
    [apiBase, apiKey],
    () => {
      revision += 1;
      health.value = null;
      securityPolicy.value = null;
      identity.value = null;
    },
    { flush: "sync" },
  );

  async function refreshHealth(): Promise<void> {
    const requestRevision = ++revision;
    const requestClient = clientFactory(apiBase.value, apiKey.value);
    const [healthResult, policyResult, identityResult] = await Promise.allSettled([
      requestClient.health(),
      requestClient.securityPolicy(),
      requestClient.authMe(),
    ]);
    if (requestRevision !== revision) return;
    health.value = healthResult.status === "fulfilled" ? healthResult.value : null;
    securityPolicy.value = policyResult.status === "fulfilled" ? policyResult.value : null;
    identity.value = identityResult.status === "fulfilled" ? identityResult.value : null;
  }

  return {
    health,
    securityPolicy,
    identity,
    refreshHealth,
  };
}

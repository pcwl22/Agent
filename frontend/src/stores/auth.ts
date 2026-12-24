import { computed, ref, watch } from "vue";
import { defineStore } from "pinia";
import { ApiClient } from "@/http/client";
import type { AuthMeResponse, FrontendCapabilities, HealthResponse, SecurityPolicy } from "@/types";
import { useSettingsStore } from "./settings";

export const useAuthStore = defineStore("auth", () => {
  const settings = useSettingsStore();

  const health = ref<HealthResponse | null>(null);
  const securityPolicy = ref<SecurityPolicy | null>(null);
  const identity = ref<AuthMeResponse | null>(null);
  const connectionError = ref<string | null>(null);
  const checking = ref(false);
  const loginBusy = ref(false);
  const initialized = ref(false);

  let revision = 0;
  let initPromise: Promise<void> | null = null;

  const client = computed(() => new ApiClient(settings.apiBase));
  const isAuthenticated = computed(() => Boolean(identity.value));
  const capabilities = computed<FrontendCapabilities | null>(() => identity.value?.capabilities ?? null);
  const serviceReady = computed(() => Boolean(health.value?.rules_ready));

  watch(
    () => settings.apiBase,
    () => {
      revision += 1;
      health.value = null;
      securityPolicy.value = null;
      identity.value = null;
      connectionError.value = null;
      initialized.value = false;
      initPromise = null;
    },
    { flush: "sync" },
  );

  function isValidHealthPayload(payload: unknown): payload is HealthResponse {
    return Boolean(
      payload &&
        typeof payload === "object" &&
        "rules_ready" in payload &&
        typeof (payload as { rules_ready?: unknown }).rules_ready === "boolean",
    );
  }

  function isUnauthorizedError(reason: unknown): boolean {
    return (
      Boolean(reason && typeof reason === "object" && "status" in reason) &&
      ((reason as { status?: number }).status === 401 || (reason as { status?: number }).status === 403)
    );
  }

  async function checkPublicHealth(): Promise<HealthResponse | null> {
    const requestRevision = ++revision;
    const requestClient = new ApiClient(settings.apiBase);
    checking.value = true;
    try {
      const publicStatus = await requestClient.publicHealth();
      if (requestRevision !== revision) return null;
      if (isValidHealthPayload(publicStatus)) {
        health.value = publicStatus;
        connectionError.value = null;
        return publicStatus;
      }
      return null;
    } catch (error) {
      if (requestRevision !== revision) return null;
      health.value = null;
      connectionError.value =
        error instanceof Error ? error.message : "无法连接到后端服务，请确认服务已启动且 API 地址正确";
      return null;
    } finally {
      if (requestRevision === revision) {
        checking.value = false;
      }
    }
  }

  async function refreshHealth(): Promise<void> {
    const requestRevision = ++revision;
    const requestClient = new ApiClient(settings.apiBase);
    checking.value = true;
    try {
      const identityResult = await Promise.allSettled([requestClient.authMe()]).then(([res]) => res);
      if (requestRevision !== revision) return;

      if (identityResult.status === "fulfilled") {
        identity.value = identityResult.value;
        const [healthResult, policyResult] = await Promise.allSettled([
          requestClient.health(),
          requestClient.securityPolicy(),
        ]);
        if (requestRevision !== revision) return;
        health.value = healthResult.status === "fulfilled" ? healthResult.value : null;
        securityPolicy.value = policyResult.status === "fulfilled" ? policyResult.value : null;

        const failedResult = [healthResult, policyResult].find((result) => result.status === "rejected");
        connectionError.value =
          failedResult?.status === "rejected"
            ? failedResult.reason instanceof Error
              ? failedResult.reason.message
              : "连接检查失败，请确认 API 地址并完成用户登录"
            : null;
        initialized.value = true;
        return;
      }

      // Unauthenticated session: probe public /health instead of spamming protected /tenant-status (401).
      identity.value = null;
      securityPolicy.value = null;

      try {
        const publicStatus = await requestClient.publicHealth();
        if (requestRevision !== revision) return;
        if (isValidHealthPayload(publicStatus)) {
          health.value = publicStatus;
          connectionError.value = isUnauthorizedError(identityResult.reason)
            ? null
            : identityResult.reason instanceof Error
              ? identityResult.reason.message
              : null;
          initialized.value = true;
          return;
        }
      } catch (publicErr) {
        if (requestRevision !== revision) return;
        health.value = null;
        connectionError.value =
          publicErr instanceof Error ? publicErr.message : "连接检查失败，请确认 API 地址和后端状态";
        initialized.value = true;
        return;
      }

      // Fallback when a mock intercepts only /tenant-status and returns an empty stub for /health.
      try {
        const tenantStatus = await requestClient.health();
        if (requestRevision !== revision) return;
        health.value = isValidHealthPayload(tenantStatus) ? tenantStatus : null;
      } catch {
        if (requestRevision !== revision) return;
        health.value = null;
      }
      connectionError.value =
        identityResult.reason instanceof Error
          ? identityResult.reason.message
          : "连接检查失败，请确认 API 地址并完成用户登录";
      initialized.value = true;
    } finally {
      if (requestRevision === revision) {
        checking.value = false;
      }
    }
  }

  async function ensureInitialized(): Promise<void> {
    if (initialized.value) return;
    if (!initPromise) {
      initPromise = refreshHealth().finally(() => {
        initPromise = null;
      });
    }
    await initPromise;
  }

  async function login(username: string, password: string): Promise<AuthMeResponse> {
    loginBusy.value = true;
    connectionError.value = null;
    try {
      const authMe = await client.value.login(username, password);
      identity.value = authMe;
      await refreshHealth();
      return authMe;
    } finally {
      loginBusy.value = false;
    }
  }

  async function logout(): Promise<void> {
    try {
      await client.value.logout();
    } finally {
      revision += 1;
      identity.value = null;
      health.value = null;
      securityPolicy.value = null;
      connectionError.value = null;
      initialized.value = false;
      initPromise = null;
    }
  }

  return {
    health,
    securityPolicy,
    identity,
    connectionError,
    checking,
    loginBusy,
    initialized,
    client,
    isAuthenticated,
    capabilities,
    serviceReady,
    checkPublicHealth,
    refreshHealth,
    ensureInitialized,
    login,
    logout,
  };
});

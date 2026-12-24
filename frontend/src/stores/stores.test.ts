import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { useAuthStore } from "./auth";
import { useGovernanceStore } from "./governance";
import { useReviewStore } from "./review";
import { useSettingsStore } from "./settings";

describe("Pinia stores", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("toggles theme and updates review perspective in settingsStore", () => {
    const settings = useSettingsStore();
    expect(settings.themeMode).toBe("light");
    expect(settings.toggleTheme()).toBe("dark");
    expect(settings.themeMode).toBe("dark");
    settings.setReviewPerspective("party_b");
    expect(settings.reviewPerspective).toBe("party_b");
  });

  it("resets auth state when apiBase changes and logs out cleanly", async () => {
    const settings = useSettingsStore();
    const auth = useAuthStore();
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (String(url).endsWith("/tenant-status")) {
          return Promise.resolve(
            new Response(JSON.stringify({ status: "ok", rules_ready: true, rule_count: 40 }), { status: 200 }),
          );
        }
        if (String(url).endsWith("/security/policy")) {
          return Promise.resolve(new Response(JSON.stringify({ auth_enabled: true }), { status: 200 }));
        }
        if (String(url).endsWith("/auth/me")) {
          return Promise.resolve(
            new Response(
              JSON.stringify({ actor_id: "maker", tenant_id: "default", roles: ["contract_reviewer"], capabilities: { contract_review: true } }),
              { status: 200 },
            ),
          );
        }
        return Promise.resolve(new Response(JSON.stringify({ ok: true }), { status: 200 }));
      }),
    );

    await auth.refreshHealth();
    expect(auth.isAuthenticated).toBe(true);
    expect(auth.serviceReady).toBe(true);

    settings.setApiBase("http://localhost:9999");
    await Promise.resolve();
    expect(auth.identity).toBeNull();
    expect(auth.health).toBeNull();
  });

  it("uses public /health cleanly when unauthenticated without triggering /tenant-status 401 noise", async () => {
    const auth = useAuthStore();
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (String(url).endsWith("/auth/me")) {
        return Promise.resolve(new Response(JSON.stringify({ detail: "未登录" }), { status: 401 }));
      }
      if (String(url).endsWith("/health")) {
        return Promise.resolve(
          new Response(JSON.stringify({ status: "ok", rules_ready: true, rule_count: 40 }), { status: 200 }),
        );
      }
      return Promise.reject(new Error(`unexpected URL: ${url}`));
    });
    vi.stubGlobal("fetch", fetchMock);

    await auth.refreshHealth();
    expect(auth.isAuthenticated).toBe(false);
    expect(auth.serviceReady).toBe(true);
    expect(auth.health?.rule_count).toBe(40);
    expect(auth.connectionError).toBeNull();
    expect(fetchMock.mock.calls.map(([u]) => String(u))).toEqual(["/api/auth/me", "/api/health"]);

    await auth.checkPublicHealth();
    expect(fetchMock.mock.calls.at(-1)?.[0]).toBe("/api/health");
  });

  it("resets review workflow cleanly", () => {
    const review = useReviewStore();
    const f = new File(["test"], "demo.txt");
    review.selectFile(f);
    expect(review.selectedFileName).toBe("demo.txt");
    review.resetWorkflow();
    expect(review.selectedFile).toBeNull();
    expect(review.selectedFileName).toBe("");
  });

  it("skips governance catalog/version network requests safely when unauthenticated (logout race guard)", async () => {
    const governance = useGovernanceStore();
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await governance.fetchCatalog();
    await governance.loadRuleVersions();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(governance.ruleEditError).toBe("");
  });
});

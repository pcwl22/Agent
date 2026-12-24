import { describe, expect, it } from "vitest";
import { createSSRApp } from "vue";
import { renderToString } from "vue/server-renderer";
import TDesign from "tdesign-vue-next";
import SecurityStatusCards from "./SecurityStatusCards.vue";
import type { HealthResponse, SecurityPolicy } from "@/types";

const health = (authEnabled: boolean): HealthResponse => ({
  status: "ok",
  llm_enabled: false,
  auth_enabled: authEnabled,
  persistent_store: "json:demo",
  iteration_auto_promote_enabled: false,
  max_upload_mb: 10,
  rule_count: 40,
  rules_ready: true,
});

async function renderCards(props: {
  health?: HealthResponse | null;
  securityPolicy?: SecurityPolicy | null;
} = {}) {
  const app = createSSRApp(SecurityStatusCards, {
    health: null,
    securityPolicy: null,
    identity: null,
    ...props,
  });
  app.use(TDesign);
  return renderToString(app);
}

describe("SecurityStatusCards SSR authentication presentation", () => {
  it("never claims auth is disabled when health is unavailable", async () => {
    const html = await renderCards();
    expect(html).toContain("认证状态未知");
    expect(html).toContain("尚未确认服务端认证配置");
    expect(html).not.toContain("接口无需登录");
  });

  it("shows unauthenticated access only when backend explicitly disables auth", async () => {
    expect(await renderCards({ health: health(false) })).toContain("接口无需登录");
    const enabledHtml = await renderCards({ health: health(true) });
    expect(enabledHtml).toContain("后端已启用用户登录，请登录后使用");
    expect(enabledHtml).not.toContain("接口无需登录");
  });

  it("uses verified security policy when health request is unavailable", async () => {
    const html = await renderCards({
      securityPolicy: {
        auth_enabled: true,
        tenant_isolation: "local_single_tenant_only",
        data_redaction: "",
        retention_policy: "",
        audit_logging: "",
        external_llm_processing: "deny",
      },
    });
    expect(html).toContain("后端已启用用户登录，请登录后使用");
    expect(html).not.toContain("接口无需登录");
  });
});

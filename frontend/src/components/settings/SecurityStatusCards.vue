<template>
  <div class="security-cards-stack">
    <t-card title="运行状态" subtitle="健康检查返回的后端能力。" :bordered="true" size="small">
      <div class="status-metrics-grid">
        <div class="status-metric-item">
          <span class="metric-label">后端服务</span>
          <strong class="metric-value">{{ health ? "已连接" : "未连接" }}</strong>
          <small class="metric-desc">{{ health ? `状态 ${health.status}` : "等待检测" }}</small>
        </div>
        <div class="status-metric-item">
          <span class="metric-label">规则引擎</span>
          <strong class="metric-value">
            {{ health ? (health.rules_ready ? `${health.rule_count} 条就绪` : "未就绪") : "未知" }}
          </strong>
          <small class="metric-desc">
            {{ health?.rules_ready ? "运行时规则加载完成" : "需要初始化或启用规则" }}
          </small>
        </div>
        <div class="status-metric-item">
          <span class="metric-label">持久化</span>
          <strong class="metric-value">{{ health ? health.persistent_store : "未知" }}</strong>
          <small class="metric-desc">
            {{ health ? `上传上限 ${uploadLimitLabel(health.max_upload_mb)}` : "连接后显示" }}
          </small>
        </div>
        <div class="status-metric-item">
          <span class="metric-label">认证</span>
          <strong class="metric-value">{{ authInfo.statusText }}</strong>
          <small class="metric-desc">{{ authInfo.description }}</small>
        </div>
        <div class="status-metric-item">
          <span class="metric-label">AI 初审</span>
          <strong class="metric-value">{{ health?.llm_enabled ? "已启用" : "未启用" }}</strong>
          <small class="metric-desc">
            {{ health?.llm_enabled ? "结合外部大模型辅助分析" : "当前仅运行规则和本地能力" }}
          </small>
        </div>
      </div>
    </t-card>

    <t-card title="安全策略" subtitle="用于判断当前环境是否适合企业试点。" :bordered="true" size="small">
      <div class="status-metrics-grid">
        <div class="status-metric-item">
          <span class="metric-label">鉴权</span>
          <strong class="metric-value">{{ authInfo.policyLabel }}</strong>
          <small class="metric-desc">{{ authInfo.policyDetail }}</small>
        </div>
        <div class="status-metric-item">
          <span class="metric-label">租户隔离</span>
          <strong class="metric-value">{{ readablePolicy(securityPolicy?.tenant_isolation) }}</strong>
          <small class="metric-desc">
            {{ identity ? `当前租户 ${identity.tenant_id}` : "连接后验证隔离策略" }}
          </small>
        </div>
        <div class="status-metric-item">
          <span class="metric-label">外部 AI 数据边界</span>
          <strong class="metric-value">{{ readablePolicy(securityPolicy?.external_llm_processing) }}</strong>
          <small class="metric-desc">决定合同文本是否允许发送给外部 LLM</small>
        </div>
        <div class="status-metric-item">
          <span class="metric-label">审计留痕</span>
          <strong class="metric-value">{{ readablePolicy(securityPolicy?.audit_logging) }}</strong>
          <small class="metric-desc">覆盖审查、规则变更与人工审批事件</small>
        </div>
      </div>
    </t-card>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import type { AuthMeResponse, HealthResponse, SecurityPolicy } from "@/types";
import { readablePolicy, resolveAuthPresentation, uploadLimitLabel } from "@/utils/systemSettings";

const props = defineProps<{
  health: HealthResponse | null;
  securityPolicy: SecurityPolicy | null;
  identity: AuthMeResponse | null;
}>();

const authInfo = computed(() => resolveAuthPresentation(props.health, props.securityPolicy));
</script>

<style scoped>
.security-cards-stack {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.status-metrics-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 12px;
}

.status-metric-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px;
  border-radius: var(--td-radius-default);
  border: 1px solid var(--td-component-stroke);
  background: var(--td-bg-color-secondarycontainer);
}

.metric-label {
  font-size: 12px;
  color: var(--td-text-color-secondary);
}

.metric-value {
  font-size: 14px;
  font-weight: 700;
  color: var(--td-text-color-primary);
  word-break: break-word;
}

.metric-desc {
  font-size: 12px;
  color: var(--td-text-color-placeholder);
  line-height: 1.4;
}
</style>

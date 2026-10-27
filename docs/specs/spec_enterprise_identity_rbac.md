# 企业身份与 RBAC 最小切片规格

浏览器操作员通过 `POST /auth/login` 获取 HttpOnly 会话 Cookie，`GET /auth/me` 将会话映射为同一套
`ActorContext`。`APP_API_CREDENTIALS_JSON` 和 `APP_API_KEY` 仅供受控自动化客户端或迁移期兼容使用，
不再作为前端用户登录入口。

## 目标与边界

本切片只建立可替换的身份上下文、路由级授权和可归责审计，不修改合同审查核心
`app/agent.py`，也不改变迭代服务或 PostgreSQL 状态机。

## 身份契约

`ActorContext` 包含 `actor_id`、`tenant_id`、`credential_id`、`roles`、`scopes`、
`auth_method`。路由授权只依赖该上下文，不直接依赖 API Key，因此后续接入 OIDC、
企业 SSO 或服务账号时无需重写业务路由。

多凭证通过 `APP_API_CREDENTIALS_JSON` 配置。该值必须是 JSON 数组，每项只允许：

- `credential_id`
- `actor_id`
- `tenant_id`
- `roles`
- `scopes`
- `key_sha256`
- `expires_at`
- `revoked`

配置中禁止保存明文 Key。运维人员在安全边界外生成随机 Key，只把其 SHA-256 十六进制
摘要写入配置；服务收到 Key 后计算摘要，并使用常量时间比较匹配凭证。凭证 ID 和摘要必须
全局唯一，`expires_at` 必须是带时区的 ISO 8601 时间。撤销或过期凭证与错误 Key 一样返回
401，不泄露凭证状态。

兼容映射：

- 配置 `APP_API_KEY` 后，合法的旧 Key 映射为
  `actor_id=legacy-api-key`、`tenant_id=legacy`、`credential_id=legacy-api-key`、
  `roles=[system_admin]`、`scopes=[*]`。
- 同时配置多凭证和旧 Key 时，两种方式都生效；新部署应只使用多凭证配置。
- 非生产环境未配置 Key 时维持原有免认证行为，但显式映射为
  `actor_id=local-development`、`tenant_id=local-development`、
  `credential_id=development-auth-disabled`、`roles=[system_admin]`，审计可识别这一不安全模式。
- 生产环境必须至少配置一种认证方式；无效的多凭证 JSON、重复标识、错误摘要、明文 Key
  字段或无时区过期时间都在启动安全校验阶段拒绝。

## 授权规则

- 授权必须同时满足角色和 scope；角色满足但 scope 缺失、或 scope 满足但角色缺失，均返回 403。
- 本地未配置认证时的 `system_admin + *` 和 legacy API key 的 `system_admin + *`
  保持兼容，但生产多凭证不得依赖这一兼容路径。
- `PATCH /rules/{id}`、`DELETE /rules/{id}`、
  `POST /rules/versions/{id}/rollback`：仅 `system_admin` 且具有
  `rules:break_glass`。这是直接改变生产 runtime 的紧急路径。
- `POST /rules/versions`：`system_admin` 且具有 `rules:version:write`。
- `DELETE /rules/versions/{id}`：`system_admin` 且具有 `rules:break_glass`。
- 合同上传审查、异步审查任务、报告读取/PDF、发现复核、人工发现和条款修改要求
  `contract:review`；`reports:delete` 在此基础上额外控制报告删除。
- 评估摘要、真实样本、反馈改进和规则候选读取要求 `evaluation:read`；写入与验证继续
  分别要求 `evaluation:write`、`evaluation:verify`。
- `/audit-logs` 要求 `audit:read`，普通业务凭证不得读取合规审计轨迹。
- 规则列表和版本查询要求 `rules:read`；规则文本测试要求 `rules:test`，均不授予生产
  runtime 写权限。
- `POST /iterations`：`rule_proposer`、`automation` 或 `system_admin`，且具有
  `iteration:evaluate`。
- `POST /iterations/autonomous-cycle`：`automation` 或 `system_admin`，且具有
  `iteration:evaluate`。
- `POST /iterations/{id}/canary`：`release_manager` 或 `system_admin`，且具有
  `iteration:deploy`。
- `POST /iterations/{id}/approve`：`rule_approver` 或 `system_admin`，且具有
  `iteration:approve`。
- `POST /iterations/{id}/rollback`：`release_manager` 或 `system_admin`，且具有
  `iteration:rollback`。
- 身份合法但角色不满足时返回 403；能力或状态问题仍使用既有 409/503 语义。
- `require_roles` 使用“任一角色满足”语义；`require_scopes` 要求全部 scope，`*` 为通配。

## 权威能力清单

`GET /auth/me` 返回当前认证主体及前端可直接消费的权威 capability，不返回 Key 或摘要：

- `rules_read` ↔ `rules:read`
- `rules_test` ↔ `rules:test`
- `rules_break_glass` ↔ `system_admin + rules:break_glass`
- `rules_version_write` ↔ `system_admin + rules:version:write`
- `iteration_evaluate` ↔ `rule_proposer/automation/system_admin + iteration:evaluate`
- `iteration_read` ↔ `iteration:read`，用于读取迭代、审批事件与 Canary 观测
- `iteration_deploy` ↔ `release_manager/system_admin + iteration:deploy`
- `iteration_approve` ↔ `rule_approver/system_admin + iteration:approve`
- `iteration_rollback` ↔ `release_manager/system_admin + iteration:rollback`
- `iteration_delete` ↔ `system_admin + iteration:delete`，用于删除终态迭代记录并保留独立审计日志

前端导航必须按上述 capability fail closed；身份尚未加载时只显示系统设置，不通过角色名称自行推断权限。

后端路由仍是最终授权边界；前端 capability 只用于隐藏或禁用不可执行操作，不能替代服务端
角色和 scope 校验。`system_admin` 不自动绕过 scope，只有显式 `*` 才是 scope 通配。

## 租户依赖隔离

租户只能来自认证后的 `ActorContext.tenant_id`，不得接受查询参数、请求体或独立请求头覆盖。

- `get_tenant_store` 从根 store 创建 tenant-bound store；PostgreSQL 调用
  `root.for_tenant(actor.tenant_id)`，本地 JSON/InMemory store 在数据库租户化完成前维持
  legacy 单 store 行为。
- `get_tenant_agent` 按规范化后的 `tenant_id` 缓存独立 `ContractReviewAgent`。同一租户复用
  同一实例，不同租户不得共享可变 `rule_engine` 或 `_shared_revision`。
- Agent 缓存的首次创建必须并发安全；应用关闭、`close_store()` 和测试
  `reset_overrides()` 必须清空缓存，防止规则状态跨生命周期泄漏。
- reports、rules、evaluation、iterations 的受保护 HTTP 路由全部使用 tenant dependencies；
  jobs 的创建、查询和人工重试同样绑定请求租户，`/audit-logs` 使用 tenant store。
- `system.health` 继续读取根 store；worker 的框架无关内部 fallback 继续使用
  `get_store` / `get_agent`，由 worker 按配置租户显式绑定后调用。

## 审计与过渡约束

上述受保护操作的审计 `detail` 增加：

- `actor_id`
- `actor_roles`
- `actor_scopes`
- `actor_auth_method`

现有审批/回滚请求体中的 `actor` 暂时保留，避免破坏客户端请求结构；它只以
`claimed_actor` 写入审计，不能作为权威身份。服务和存储中的 `approved_by`、
`rollback_actor` 必须使用认证 `actor_id`。后续版本化 API 可移除该兼容字段，并加入
maker-checker（禁止候选创建者自审批）。

## TDD 验收

1. 角色和 scope 依赖可通过 FastAPI dependency override 独立测试。
2. 无权限主体在进入 store/service 前得到 403。
3. 合法旧 API Key 能通过三个控制面端点的 RBAC。
4. 审计同时记录旧请求体 `claimed_actor` 与认证 ActorContext，服务只使用后者。
5. 多凭证正确映射 actor、tenant、credential、角色和 scope，不同租户互不混淆。
6. 撤销、过期和错误摘要的凭证统一返回 401。
7. 生产配置拒绝明文 Key、非法/重复摘要以及完全未配置认证的启动方式。
8. PostgreSQL tenant store 只能绑定认证 ActorContext 中的 tenant，客户端参数不能覆盖。
9. A/B 租户 Agent 实例不同，同租户重复获取复用，规则 snapshot/revision 修改互不影响。
10. reset 和 close 都清空租户 Agent 缓存；本地 store 继续使用 legacy 单实例。
11. 每个治理写接口分别覆盖“只有角色”“只有 scope”“角色与 scope 同时满足”三类测试。
12. break-glass 接口不能被普通 `rule_approver`、`release_manager`、`automation` 或
    `contract_reviewer` 凭证调用。

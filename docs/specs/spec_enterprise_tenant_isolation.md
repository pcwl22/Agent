# 企业级多租户隔离规格

## 目标与边界

本阶段在不修改合同审查核心流程的前提下，把持久化数据纳入 PostgreSQL
租户边界。应用身份中的 `tenant_id` 是租户上下文的唯一来源；数据库会话必须在
事务开始后设置 `app.tenant_id`，数据库 RLS 负责最后一道隔离。

## 数据模型

- `tenants` 保存租户标识、显示名称和启停状态；迁移建立 `default` 租户。
- 业务表均增加非空 `tenant_id` 外键，升级前的历史数据统一回填到 `default`。
- 业务表的 `tenant_id` 默认取事务内的 `current_setting('app.tenant_id', true)`；
  存储层无需在每条 INSERT 重复传值，未设置上下文时则由 `NOT NULL` 约束拒绝写入。
- `reports`、任务、审计、评估、规则和自主迭代控制面全部受同一租户边界保护。
- 审查任务幂等唯一索引改为
  `(tenant_id, idempotency_scope, idempotency_key_hash)`，相同幂等键可在不同租户独立使用。
- 查询热点索引均以 `tenant_id` 为前导列，避免跨租户扫描。

为降低首次迁移风险，本阶段保留 `report_id`、`job_id`、`scope`、`version_id`、
`iteration_id` 等现有全局主键。后续 schema 版本在完成所有外键和存储 API
租户化后，再迁移为 `(tenant_id, resource_id)` 复合主键；在此之前，调用方仍应生成
全局唯一资源 ID。

## RLS 与运行时角色

- `tenants` 及全部租户业务表启用并强制执行 RLS（`ENABLE` + `FORCE`）。
- 每张表的 `tenant_isolation` policy 对读写同时校验：
  `tenant_id = current_setting('app.tenant_id', true)`。
- 未设置租户上下文时表达式结果不为真，因此运行时默认看不到数据，也不能写入。
- migration 幂等创建 `contract_agent_runtime`，并强制为
  `NOLOGIN NOSUPERUSER NOBYPASSRLS`；该角色只通过部署使用的登录角色继承/切换，获得
  `public` schema、表和序列的运行时权限。
- `tenants` 是管理面资源，运行时角色只有读取权限，不能创建、更新或删除租户；租户预置
  由 migration/schema owner 或后续独立管理面完成。
- 运行时角色仅可读取 `alembic_version` 完成启动校验，不能修改 migration 状态。
- 运行时角色属于 PostgreSQL cluster 级对象；数据库级 migration 回滚不会删除该角色，
  避免测试库回滚破坏同一 cluster 中的生产库。
- 表所有者也受到 `FORCE RLS` 约束。migration 仍由 schema owner 执行，应用事务使用
  `contract_agent_runtime` 权限。

## 验收标准

1. 从 `20260710_0005` 升级时，所有历史行被回填到 `default` 且 `tenant_id` 为 `NOT NULL`。
2. PostgreSQL catalog 显示所有租户表同时开启并强制 RLS，且 policy 完整存在。
3. 运行时角色不能登录、不是超级用户、不能绕过 RLS。
4. 运行时角色设置 `default` 时可读取默认租户数据，切换为其他租户后不可见。
5. 幂等唯一索引和热点索引均包含租户前缀。

## 独立 worker 与任务载荷

- `WORKER_TENANT_IDS` 是独立 worker 的租户白名单，CSV 格式，默认仅包含 `default`；空配置
  启动失败，重复项按首次出现顺序去重。
- 每轮轮询都从 root store 创建 tenant-bound store，并取该租户独立缓存的 Agent；传给
  `run_queued_jobs_once` 的 store 与 Agent 必须属于同一租户。
- worker ID 使用进程级随机前缀和租户稳定后缀，防止不同租户共享 lease owner 身份。
- 非 `default` 租户禁止在不支持 `for_tenant` 的 legacy JSON/InMemory store 上运行。
- 新任务载荷写入 `job_payloads/<tenant_id>/`；租户目录经过路径安全规范化。数据库中已持久化
  的旧平铺路径继续按原路径读取，升级不要求搬迁历史文件。
- PostgreSQL 集成测试必须证明 tenant A 的 worker batch 不能 claim tenant B 的 queued job。

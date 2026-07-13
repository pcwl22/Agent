# 企业级追加式审计哈希链规格

## 目标

审计日志必须具备租户隔离、原子排序、可验证完整性和数据库级防篡改能力。应用业务代码
不能直接写表，只能调用 PostgreSQL 安全函数追加事件；现有审计调用接口保持兼容。

## 链结构

- 每个租户拥有独立的 `tenant_sequence`，从 1 连续递增。
- 每条事件保存 `prev_hash` 和 `event_hash`；首条事件的前序哈希为 64 个 `0`。
- `audit_chain_heads` 保存每租户的最后序号与哈希。追加函数锁定该行，因此并发写入不会
  产生重复序号、断号或分叉。
- SHA-256 输入由数据库 `compute_audit_event_hash` 统一规范化，覆盖租户、序号、前序哈希、
  action、资源、detail、actor、credential、request 元数据和 UTC 微秒时间。
- `verify_audit_chain` 会重新计算全部事件哈希，并同时核对连续序号、前序指针和链头。

## 写入与权限

- `append_audit_event` 为 `SECURITY DEFINER`，从
  `current_setting('app.tenant_id', true)` 获取租户，不接受调用方覆盖租户。
- `contract_agent_runtime` 对 `audit_logs` 只有 `SELECT`，对 `audit_chain_heads` 只有
  `SELECT`，并仅获得追加函数和哈希函数的 `EXECUTE`。
- `UPDATE`、`DELETE`、`TRUNCATE` 由权限和数据库 trigger 双重拒绝。
- `actor_id`、`credential_id`、`request_id`、`request_method`、`request_path` 使用独立列，
  同时保留原始 JSON detail 以兼容现有审计消费者。

## 关键 mutation 的 fail-closed 边界

- iteration 审批晋级与回滚使用 `PostgresStore._append_audit_with_cursor`，在候选、审批记录、
  规则版本、runtime、iteration 和 domain event 的同一个 PostgreSQL 事务内追加审计链事件。
- 审批写入 `iteration.approve`，回滚写入 `iteration.rollback`；认证 actor 和 credential
  同时写入独立审计列，角色、scope、认证方式及兼容的 claimed actor 保存在 detail。
- 审计函数、权限、哈希或链头写入发生任何异常时，统一抛出 `AuditWriteError`，整个业务事务
  回滚，Agent 内存规则快照也不会更新；HTTP 控制面返回 503。
- approve/rollback 路由不再在提交后执行 best-effort 重复审计。Domain event 用于状态时间线，
  compliance audit 用于不可篡改追责，两者同事务但职责不同。

## 迁移与运维

- `20260710_0007` 启用 `pgcrypto`，不会删除或重建旧日志。
- 旧事件按租户内 `(created_at, id)` 排序回填序号与哈希，事件数量保持不变；detail 中已有
  的身份和请求字段同步到独立列。
- 为使非超级用户 schema owner 能覆盖所有租户，migration 只在同一 DDL 事务的回填窗口
  暂时取消 `audit_logs` 的 `FORCE RLS`，RLS 本身保持启用，回填后立即恢复强制模式。
- migration 完成后，任何直接修改历史日志的操作都会失败。需要修复审计数据时必须采用
  经审批的新 migration，并保留数据库备份和变更记录。

## 验收标准

1. 每个租户链独立、序号连续、`prev_hash` 指向前一事件。
2. 16 路并发追加不产生重复、断号或分叉。
3. 运行时直接 INSERT 以及任何 UPDATE、DELETE、TRUNCATE 均失败。
4. 旧日志迁移前后数量一致，链头与最后事件一致。
5. 正常链的 `verify_audit_chain` 返回 `valid=true`。
6. iteration 审批或回滚的审计追加失败时，候选、审批、版本、runtime、iteration、domain
   event 和审计链头全部保持原值；成功时每个 mutation 只有一条 compliance audit。

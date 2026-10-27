# 企业级规则治理写强审计规格

状态：第二阶段实施中

## 不可变边界

- 不修改 `app/agent.py` 的合同审查核心流程。
- PostgreSQL 是共享、生产和多租户部署的治理控制平面。
- append-only compliance audit 与治理性状态变更必须共享同一数据库事务。

## G1 PostgreSQL 规则 update/delete

1. 规则 update/delete 必须以当前 `rule_runtime_state.revision` 作为 CAS 前提。
2. runtime snapshot、revision 和 `rule.update` / `rule.delete` compliance audit 必须在同一
   PostgreSQL 事务提交。
3. audit append、哈希链、权限或链头更新失败时，runtime revision、snapshot 和 Agent 内存
   snapshot 必须全部恢复到操作前状态，并向调用方传播 fail-closed 错误。
4. CAS 冲突不得追加成功审计，服务必须重新同步共享 runtime 后返回冲突。
5. 成功 mutation 只产生一条 compliance audit，不再在事务提交后重复 best-effort 写入。
6. audit detail 必须经过统一 DLP；不得记录合同正文、未脱敏示例或认证密钥。

## G2 PostgreSQL 规则版本治理

1. 保存规则版本、激活对应 runtime 和 `rule.version.save` audit 必须同事务提交；CAS 或 audit
   失败时不得遗留孤立版本记录，也不得改变 active version。
2. 删除非激活版本和 `rule.version.delete` audit 必须同事务提交；当前 active version 必须保持
   不可删除，冲突时不得追加成功审计。
3. 指定版本回滚必须在事务内读取目标版本、验证 artifact attestation、CAS 更新 runtime，并
   追加 `rule.version.rollback` audit。验签、CAS 或 audit 任一步失败都不得改变 runtime。
4. 三类 mutation 均须保存 actor、credential 和请求元数据独立列；roles/scopes/auth method 等
   认证上下文保存在经过 DLP 的 detail。

## G3 本地开发兼容语义

不具备 PostgreSQL 原子 mutation 能力的 JSON/InMemory store 保留现有开发兼容行为：状态
写入后使用 best-effort audit。该模式不声明强审计保证，不得用于共享治理控制平面。

## G4 后续阶段

以下治理写仍需迁移到相同的原子事务边界：

- 其他会改变共享规则 runtime、版本或候选状态的管理入口。

## 第一阶段验收

1. PostgreSQL update/delete 成功时 runtime revision 增加且哈希链新增对应事件。
2. 强制 audit append 失败时数据库 runtime、Agent 内存 snapshot 和审计链头均保持不变。
3. InMemoryStore 的规则服务回归测试继续通过。
4. 版本保存审计失败时 version insert 与 runtime activation 同时回滚。
5. 版本删除审计失败时目标版本仍存在；active version 永远不能删除。
6. runtime 回滚只接受通过 artifact 验证的目标版本，审计失败时 revision 和 active version 不变。

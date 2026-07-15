# 生产规则基线修复规范

状态：已实现并完成生产修复验证（2026-07-15）

## 背景

生产 PostgreSQL 可能保留开发阶段创建的 unsigned 激活版本，同时 runtime 快照为空。
生产运行时必须拒绝 unsigned artifact，因此常规规则同步和保存接口均不能用于修复该状态。

## 安全约束

1. 修复工具默认只读；只有显式传入 `--apply` 才允许写入。
2. 输入只能来自当前中文 YAML 规则库，不读取或恢复 CUAD 规则。
3. YAML 快照必须恰好包含预期数量的规则，且所有规则均启用。
4. 新基线必须使用生产 Ed25519 key 签名，并在写库前独立验签。
5. 写入必须调用 PostgreSQL 的版本、runtime 激活、审计三者同事务接口。
6. runtime 更新使用读取到的 revision 做 CAS；并发修改时整体失败，不允许留下孤立版本。
7. 原 unsigned 版本作为历史证据保留，但不得继续处于激活状态。
8. 写入后必须重新读取 version/runtime，独立验签，并验证审计链。
9. 当前 runtime 已满足规则数量且 active artifact 独立验签通过时，重复 apply 必须拒绝。
10. apply 写入前必须验证现有审计链；链已损坏时不得创建版本或更新 runtime。

## 命令契约

```powershell
python -m scripts.repair_production_rule_baseline
python -m scripts.repair_production_rule_baseline --apply
```

默认预期 40 条规则。可用 `--expected-rule-count` 显式修改预期，但不能跳过数量和启用状态检查。
命令输出不得包含数据库凭证、API key、私钥、公钥正文或凭证哈希。

## 验收标准

- dry-run 输出当前 revision、当前 active version、YAML 规则数、签名状态和拟创建版本，不写库。
- apply 后 runtime 规则数等于预期值，active version 指向新基线，revision 增加 1。
- 新版本 `artifact_attestation.status=signed` 且 key id 为当前受信 key。
- 旧 unsigned 版本仍能在版本历史中查询，但 `is_active=false`。
- `/health` 返回规则就绪，认证后的 `GET /rules` 返回预期条数。
- PostgreSQL 审计链验证通过，并包含本次 `rule.baseline.repair` 事件。

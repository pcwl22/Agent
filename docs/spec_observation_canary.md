# 观测型 Canary 规格

## 目标与冻结边界

本阶段在不修改 `app/agent.py`、不替换用户可见审查结果的前提下，为已经通过离线质量门禁
的规则 iteration 增加线上观测证据。Canary 只运行隔离的候选 `RuleEngine`，记录与当前生产
报告中规则发现的差异和耗时；候选结果永远不写入或返回为用户报告。

## 部署状态机

- 质量门禁通过且状态为 `evaluated`、`awaiting_approval` 或 `promoted` 的 iteration 可以创建
  observation-only canary；候选 snapshot 和摘要必须完整且匹配。
- deployment 初始为 `observing`。达到 `min_observations` 后，回归率不超过阈值则变为
  `ready`，超过阈值则变为 `rollback_recommended`。
- 同一 iteration 同时最多存在一个 `observing`/`ready` deployment。被建议回滚后可由治理
  流程修复并创建新的 deployment。
- iteration 若存在 canary，只有最新 deployment 为 `ready` 才允许执行 full promotion；
  `observing` 和 `rollback_recommended` 都必须阻断晋级。历史回归 deployment 保留审计证据，
  但修复后新建且通过的 deployment 可以解除阻断。
- 状态首次进入 `rollback_recommended` 时，必须在 iteration event stream 追加
  `iteration.canary.rollback_recommended`。

## 稳定路由与观测语义

- 路由使用 `SHA-256(deployment_id + routing_key)` 映射到 10,000 个 basis-point bucket；相同
  deployment 和 routing key 永远得到相同结果。
- routing key 优先使用报告 `source_sha256`，其次 `current_text_sha256`，最后使用 report ID。
- 候选只运行确定性规则引擎，不触发第二次 LLM 调用。
- observation 记录 baseline/candidate 规则 finding 数量、增加/移除签名、baseline/candidate
  latency、latency delta、错误代码和是否构成回归。
- 候选异常、超过 latency delta 阈值，或移除生产报告中的高/中风险规则 finding，均按回归
  计数；增加 finding 只记录，不自动判定为回归。
- observation 写入或候选执行失败不得改变、延迟提交或覆盖用户报告；观测错误降级为内部
  记录和日志。

## 数据与租户边界

- migration `20260710_0008` 新增 `deployments` 和 `shadow_observations`。
- 两表都包含非空 `tenant_id`、外键、租户前导索引、强制 RLS，并由 transaction-local
  `app.tenant_id` 自动填充。
- runtime role 只获得所需 DML 和序列权限；不同租户不能查看 deployment、observation 或
  借助外键关联其他租户 iteration。
- observation 对同一 `(tenant_id, deployment_id, routing_key_hash)` 幂等，重试不得重复放大
  回归率。

## 验收标准

1. 稳定 hash 路由对相同输入可复现，0% 永不选中、100% 必定选中。
2. candidate observation 前后 `ReviewReport` 序列化结果完全一致。
3. tenant A/B 的 deployments 和 shadow observations 互不可见。
4. 达到最小样本后超过回归阈值，deployment 进入 `rollback_recommended` 并产生 iteration event。
5. `observing` 或 `rollback_recommended` canary 阻止 iteration full promotion。

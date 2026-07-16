# 企业级 Agent 自主迭代与治理规格

状态：实施中

## 不可变边界

- `app/agent.py` 的合同审查主流程、规则+LLM 合并逻辑和报告产出行为冻结，本阶段不得修改。
- 自主升级只能通过规则候选、隔离评估、版本化激活和回滚机制影响规则运行时状态。
- 测试代码、评估集、规则管理、数据层、API、worker、前端和部署体系可按企业级要求调整。

## S1 迭代运行状态机

验收条件：

1. 每次迭代拥有唯一 ID、候选 ID、模式、基线 revision、策略、评估结果和完整事件流。
2. 状态转换使用 PostgreSQL CAS，重复请求和并发审批不能重复晋级。
3. 支持 shadow、manual 和 auto 三种模式。
4. 失败、阻断、晋级和回滚原因可追溯，原始异常不进入公开响应。

## S2 隔离评估与质量门禁

验收条件：

1. 候选在独立 RuleEngine 快照中应用，不修改生产 runtime 和核心 Agent。
2. 基线与候选使用相同样本集和相同规则评估函数。
3. 门禁至少覆盖样本数、平均 recall 降幅、failed/missed/violations/unexpected 增量。
4. 门禁失败时不得改变候选状态、规则版本或 runtime revision。
5. 客户端只能收紧服务端 `DEFAULT_POLICY`，不得降低 `min_cases`、提高 recall
   允许降幅或提高 failed/missed/violations/unexpected 允许增量。
6. API schema 必须拒绝越界、未知策略字段；服务层必须独立执行相同校验，避免脚本、worker
   或未来非 HTTP 调用绕过 API 校验。
7. 已持久化的历史 iteration 在审批前再次校验策略；旧的弱化策略 artifact 不得晋级。
8. 晋级数据集只允许使用完成双人验证且位于 validation/holdout 的真实样本。合成样本只能
   用于独立 smoke 回归，不计入 `min_cases`，不得写入晋级数据集摘要冒充真实证据。
9. 每条真实样本必须声明中立、甲方或乙方审查视角；基线与候选评估必须将该视角传入规则
   引擎。角色字段参与数据集 artifact 身份，角色变化后样本回到 quarantine 重新验证。

策略边界：

- `min_cases`：40 到 1,000,000，且不得低于 `DEFAULT_POLICY.min_cases`；数值越高越严格。
- `max_recall_drop`：-1.0 到 0.0，且不得高于默认值；负值表示要求 recall 提升。
- 四个 `max_*_increase`：-1,000,000 到 0，且不得高于默认值；负值表示要求对应错误数下降。
- 调整默认策略时，服务端比较逻辑仍以运行时 `DEFAULT_POLICY` 为唯一基线，不能只依赖
  Pydantic 字段边界。

## S3 审批、受治理晋级与回滚

验收条件：

1. shadow 模式只评估；manual 和 auto 模式通过后均等待独立审批，自动生成器不得审批自己提出的变更。
2. 晋级时候选 accepted、规则版本写入和 runtime 激活使用既有 PostgreSQL 单事务。
3. 审批前 runtime revision 已变化时拒绝使用过期评估结果。
4. 已晋级迭代可以生成新回滚版本并恢复基线快照。
5. 晋级事务必须校验 artifact 摘要，并至少包含一名不同于提议者的审批人。

### S3.1 旧候选采纳接口封堵

1. `POST /feedback/rule-candidates/{candidate_id}/accept` 仅作为历史兼容路径保留，必须返回 `409 Conflict`，并明确引导调用 `POST /iterations`。
2. 旧接口不得读取后再修改候选状态，不得更新规则快照、创建规则版本或激活 runtime revision；底层 PostgreSQL 原子晋级方法保留给受质量门禁保护的迭代服务使用。
3. 只有 `narrow` 和 `promote` 候选可以创建可晋级 iteration；`review` 和 `observe` 仅表示继续人工判断或收集证据，服务必须在创建 iteration 记录前拒绝。
4. 前端规则候选队列不得调用旧 accept 接口，只能提示用户进入迭代控制台完成隔离评估、审批与晋级；驳回候选仍可在原队列执行。
5. 驳回接口确认候选状态为 `rejected` 后，该候选必须立即从只展示 `open` 状态的规则候选队列移除。前端不得因随后一次短暂旧读而重新显示已驳回候选；后端仍保留该记录和审计事件，供历史查询与追溯。
6. 对已知、未知或已处理候选的旧 accept 请求均 fail closed，避免通过资源枚举或历史客户端行为重新引入绕过路径。
7. 仅 `system_admin` 可删除终态迭代运行记录；`pending` 和 `evaluating` 记录必须拒绝删除。删除控制面关联记录后，独立审计日志必须保留删除主体和迭代标识。

### S3.2 前端候选评估入口

1. 规则候选队列的“前往迭代控制台评估”必须使用 `POST /iterations` 创建 `manual` 迭代，不能只展示引导提示。
2. 创建前应复用同一候选已有的迭代；若并发创建返回 `409 Conflict`，必须重新查询并复用刚创建的迭代，避免重复运行。
3. 创建或复用成功后必须切换到迭代控制台，并自动选中目标迭代，供用户查看质量门禁和执行人工审批。
4. 请求期间仅锁定当前候选的评估与驳回操作，并显示处理中状态；普通错误和无法恢复的冲突必须留在候选页面展示，不得误跳转。

## S4 自主循环与治理

验收条件：

1. 系统可以从高优先级人工反馈自动生成去重候选并运行 shadow/auto 循环。
2. auto 模式必须由显式配置开启，默认关闭。
3. 所有创建、评估、审批、晋级、阻断和回滚动作写入 append-only 事件及审计日志。
4. 提供前端迭代控制台查看状态、门禁结果、审批和回滚。

### S4.1 自主循环契约

1. 自主循环只处理 `priority=high` 且动作为 `narrow/promote` 的已裁决反馈；没有可用证据的改进项必须跳过。
2. 候选指纹由规则 ID、动作、建议和规范化后的证据共同计算；相同指纹不得重复创建候选或迭代运行。
3. 自主生成的候选使用确定性候选 ID，并记录 `source=autonomous` 与 `fingerprint`，重试返回已有结果而不是重置候选状态。
4. 自主循环默认使用 shadow 模式；请求 auto 模式时必须显式开启 `ITERATION_AUTO_PROMOTE_ENABLED`，否则拒绝执行；该开关只允许自动评估流水线进入待审批状态，不绕过 maker-checker。
5. 单次循环必须限制候选数量，并返回 created、reused、skipped 和对应 iteration 结果，便于调度器安全重试与审计。
6. 候选持久化前必须执行统一 DLP，只保存 redacted examples、脱敏内容指纹和内容无关的 source refs；候选进入规则 snapshot 时不得重新引入原始合同标识符。
7. 自主循环在创建任何候选前先验证质量策略，弱化策略必须 fail closed 且不产生候选或迭代副作用。

## 最终验证

- Docker PostgreSQL migration 与事务集成测试。
- 自主迭代状态机、质量门禁和回滚 TDD。
- 核心 `app/agent.py` 无改动校验。
- 后端、前端、离线评估、compileall 和 `git diff --check`。

# 企业级 Maker-Checker 规格

## 冻结边界

- `app/agent.py` 的合同审查核心流程不得修改。
- 本规格只约束规则候选、隔离评估、审批和晋级控制面。

## 身份与职责分离

- 生产 API 创建的规则候选必须记录认证主体 `created_by`。
- 每个 iteration 必须记录 `proposer_actor`；API 创建时取认证主体，自主循环取自动化主体。
- 旧数据或测试直接插入且没有 creator 的候选继续兼容，按 `legacy-unknown` 提议者处理。
- 审批者必须与 `proposer_actor` 不同。自动生成器不能审批自己生成的 iteration。

## Artifact 绑定与事务不变量

- 审批必须绑定评估阶段生成的 `artifact_sha256`。
- `iteration_approvals` 保存 iteration、审批者、artifact 摘要和时间。
- 晋级事务必须锁定 iteration，并验证至少存在一条与当前评估 artifact 匹配、且审批者不同于提议者的审批记录。
- 审批记录、候选 accepted、规则版本、runtime revision 和 iteration promoted 必须在同一事务提交；任一校验失败全部回滚。
- auto 模式通过质量门禁后仍进入 `awaiting_approval`，不得由生成器自行晋级。

## 验收

- 同一主体提议并审批返回冲突，runtime 与候选状态不变。
- 独立审批者可原子晋级，审批记录可查询且摘要与评估结果一致。
- 篡改或不匹配的 artifact 不得晋级。
- 旧候选无 creator 时仍可由显式审批者完成既有测试流程。

# 生产化第二阶段规格：数据库迁移、事务、评估持久化与任务重试

状态：已完成并通过最终回归

## 开发方法

- 严格按 SDD → TDD 红灯 → 最小实现 → 绿灯 → 全量回归执行。
- 实施顺序固定为：Alembic/连接池 → 任务完成事务 → 评估 PostgreSQL 化 → 重试/死信/幂等。
- PostgreSQL 集成测试使用 Docker 中的隔离测试连接；不得删除用户现有数据或重置工作区。

## S1 Alembic 与连接池

实现状态：已完成。已增加三版 migration、schema head 校验、连接池参数和应用/worker 关闭清理。

验收条件：

1. PostgreSQL schema 由 Alembic revision 管理，`PostgresStore` 不再运行 `CREATE/ALTER TABLE`。
2. baseline migration 可在空库和已有当前表结构的数据库上执行。
3. 应用启动时校验 schema revision，不匹配时给出明确错误。
4. `PostgresStore` 复用有上限的 `psycopg_pool.ConnectionPool`，并支持显式关闭。
5. Docker PostgreSQL 集成测试验证 upgrade、revision 和基本读写。

## S2 任务完成事务

实现状态：已完成。PostgreSQL 的报告写入与任务 succeeded 更新在同一事务中执行。

验收条件：

1. PostgreSQL worker 在一个事务内校验有效 owner/lease、写报告并将任务置为 succeeded。
2. owner 不匹配或租约过期时，事务不写报告也不更新任务。
3. 事务异常时报告和任务状态同时回滚。
4. JSON/内存 store 保留现有补偿路径，接口行为兼容。

## S3 评估与候选 PostgreSQL 化

实现状态：已完成 PostgreSQL 路径。真实样本、评估趋势、候选 CAS、不可变规则版本和 runtime revision 均已持久化；JSON 路径保留为单进程开发兼容模式。

验收条件：

1. 真实样本、规则候选和 evaluation runs 在 PostgreSQL 中持久化。
2. 候选 open → accepted/rejected 使用数据库 CAS；并发只能有一个成功。
3. PostgreSQL 路径的候选采纳、规则版本写入与 runtime 激活在同一数据库事务内；文件规则发布保留单进程兼容路径。
4. 未配置 PostgreSQL 时继续支持现有 JSON 单进程开发模式。

## S4 重试、退避、死信与幂等

实现状态：已完成。任务支持延迟重试、死信、人工重新入队和 Idempotency-Key；前端复用幂等键并识别等待重试/死信状态。

验收条件：

1. ReviewJob 支持 `max_attempts`、`next_run_at`、`last_error_code` 与 dead-letter 状态。
2. 可重试失败按指数退避重新排队；不可重试失败直接终止。
3. 超过最大尝试次数进入 dead-letter，载荷按终态策略清理。
4. worker 只领取 `next_run_at <= now` 的 queued/retry 任务。
5. 创建任务支持幂等键；同一键重复提交返回同一任务且不重复保存载荷。

## 最终验证

- Alembic upgrade 与 revision 校验。
- Docker PostgreSQL 集成测试。
- Python 后端全量测试、compileall。
- 前端测试与生产构建。
- 离线评估 50/50。
- `git diff --check`。

## TDD 红绿证据

- S1：Alembic 缺失、连接池注入缺失、未迁移 schema 未拒绝共 3 个红灯，实施后 3 个通过。
- S2：原子完成接口缺失和事务回滚缺失共 2 个红灯，实施后 2 个 Docker PostgreSQL 用例通过。
- S3：评估 repository 4 个红灯、规则版本事务 1 个红灯、候选采纳事务 1 个红灯；实施后 6 个 PostgreSQL 集成测试通过。
- S4：退避、到期领取、死信 sweep、幂等 store 共 4 个红灯；任务级重试、API 幂等和人工重试继续分别先红后绿。
- 最终后端：连接 Docker PostgreSQL 后 174 个测试通过，0 跳过。
- 最终前端：25 个测试通过，生产构建成功。

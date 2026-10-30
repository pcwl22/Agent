# 异步队列准入验收（2026-10-30）

实现口径和运维说明见[异步准入](../../job_admission.md)。默认 `JOB_TENANT_MAX_INFLIGHT=0`，不从阶段 12 的短窗口样本推定生产额度；
本次仅在全新隔离项目中显式启用 1/2 个额度，未部署、迁移或调整现有运行环境。

## 正确性与回归

- 核心：910 passed / 104 skipped；覆盖率 75.70%。未配置 PostgreSQL 时集成项显式跳过。
- 全新隔离 PostgreSQL：1010 passed / 4 skipped；跳过项是 2 个本地适配器不适用的 RLS/跨进程锁组合和 2 个未配置 Milvus 的检查。
- 前端单元：104 passed；既有 Playwright 端到端：26 passed。TypeScript 和生产镜像前端构建通过。
- mypy：56 个文件；Ruff、diff 和 Compose 配置展开通过。
- 原始日志：`artifacts/stage13-core.log`、`artifacts/stage13-postgres.log`、`artifacts/stage13-frontend-tests.log`、`artifacts/stage13-e2e.log`。

并发测试在同一租户向额度 3 提交 16 个不同请求，严格只接收 3 个；并发同键请求只创建一个任务、载荷和审计。
满额时同键同指纹重放优先于额度检查，不同指纹仍是 409。真实 PostgreSQL 验证不同租户的额度与 advisory lock 独立，RLS 无跨租户可见性。

退避、自动重试、过期租约及模拟崩溃后的 running 状态持续占额；终态或耗尽租约 sweep 后才能释放。
新建与人工重新入队竞争同一额度只能一方成功；重入队拒绝及审计失败保留原死信全部轮次字段。
载荷原子移动失败不产生任务、幂等记录或临时文件；审计写入后注入错误仍回滚任务、幂等映射与合同关联，重试可再次使用原键。
关闭上限后保持历史准入与重放兼容；不支持新事务端口的存储启用上限时失败关闭，返回 503。

## 实际构建与 HTTP/worker

实际构建项目：`agent-verify-ae39c5fdc65a4949`，证据为 `artifacts/admission/<项目>/result.json`；`build_skipped=false`。

- 后端：`contract-agent-backend:stage13-current`，`sha256:4d6a0e021a13f187d8a56aa092b255cbff1a4a635187c087c9a5677c9d74db2b`。
- 前端：`contract-agent-frontend:stage13-current`，`sha256:8143619e83423baf41db0c8757abf1f4f3b69c0f9e5184531b35ac8518d078e7`。
- 源码清单：`61433d17f983a7f0aebc28cd52405a77489ec89c69a56c4e52b425047cad6a03`。演练 HEAD 为阶段 12 提交加本阶段实现；以清单固定实际内容，随后整理提交。

两个随机新租户、每租户上限 2，16 次并发审查为 4 接收 / 12 次 429，全部拒绝均返回 `job_queue_full` 和 `Retry-After: 5`。
满额重放仍返回原任务；同键不同审查视角返回 409。API 实际重启后，满额拒绝和重放行为保持。
独立 worker 完成初始 4 份报告后，先前被拒绝的键再接收 2 个任务，最终 6 个任务与 6 份报告全部完成，载荷数回到 0。
runtime/RLS 逐租户读取任务、关联、报告与创建审计；各阶段数量一致，跨租户查询为 404。
16 份已上传合同保持独立生命周期，拒绝不会删除合同，也不留下任务占位。

## 浏览器与输入保持

使用 Playwright CLI，在另一个随机项目
`agent-verify-d7e46fa4bef84c78` 中复用同一镜像；证据在 `artifacts/ui/<项目>/result.json`，没有再次构建。
临时后端启用额度 1、预置一个 queued 任务；所有请求来自真实浏览器与真实 API，没有 mock 拒绝响应。

1. 通过文件选择器选择合成中文合同并提交；返回 429 后，手机/桌面页面均显示等待后手动重试提示。
2. DOM 检查文件选择仍为 1，文件名保持，审查视角保持中立；合同列表新增一条待审查记录。
3. 等待期间网络中只有一次 upload（201）和一次 review（429），没有自动重提。
4. 启动隔离 worker 完成预置任务，随后从界面手动重试；网络仅新增 review（202），两次请求幂等键相同，无第二次 upload。
5. 四个 Agent 完成后清空文件选择；最终数据库只有预置与用户上传两份合同，任务都成功。浏览器会话随后关闭。

截图和请求证据位于 `output/playwright/stage13-*`；390px 拒绝提示可完整换行。控制台唯一 HTTP 错误为预期的 429。

## 配套恢复与清理

`agent-verify-4e6e80d5e7f74c69` 复用上述实际构建镜像（`build_skipped=true`），通过审查/导出、数据库/文件配套恢复、
已完成 checkpoint 复用、后端换 IP 无 reload 恢复，以及恢复前后 Histogram/数据库时间线精确对账。

三个项目的源码清单与镜像 ID 一致，`source_unchanged=true`、`cleanup_errors=[]`。
另外按生成名称独立确认负载/UI/交付测试容器、卷、网络及 PostgreSQL 回归容器均无残留，保留镜像和证据。

Release Quality 先实际构建 `delivery-ci` 镜像并完成配套恢复，再显式复用相同标签运行准入工具，分别上传
`delivery-verification` 与 `admission-verification`；最终远端结果以 PR 当前 HEAD 为准。

这些检查证明所列并发、事务与恢复路径，不确定生产排队 SLO、默认额度、长期稳定性或真实模型容量。
JSON/内存仅承诺本地单实例锁语义；多文件断电/跨进程保证以 PostgreSQL 为准。

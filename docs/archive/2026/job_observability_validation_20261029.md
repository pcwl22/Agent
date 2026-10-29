# 任务运行观测验收（2026-10-29）

本阶段实施范围与指标口径见[运行观测说明](../../job_observability.md)。

## 本地回归

- 核心后端：849 passed / 90 skipped，覆盖率 75.38%。
- 全新隔离 PostgreSQL：937 passed / 2 skipped；跳过项为未配置 Milvus。
- 定向时间/指标/健康/重试/调度/交付回归：69 passed / 7 skipped；额外指标数值对账检查 20 passed。
- mypy：55 个文件；Ruff 与 diff 检查通过。
- promtool 3.5.0：15 条规则格式通过，8 组规则测试通过。工具镜像摘要固定为 `sha256:63805ebb8d2b3920190daf1cb14a60871b16fd38bed42b857a3182bc621f4996`，不加入应用镜像。

原始日志保留于 gitignored 的 `artifacts/stage11-core.log`、`artifacts/stage11-postgres-final.log`，
告警测试输入为 `deploy/monitoring/job-alerts.test.yml`。

## 旧库迁移往返

只对工具新建的 PostgreSQL 容器执行：迁移到 `20261001_0019`，插入带默认租户的旧任务，
升级至 `20261029_0020`，确认四个新增字段为空且任务状态/尝试次数不变；
降级至 19 后任务仍存在，再升级至 20 后空值仍保留。清除该合成测试行后执行全部后端回归。
日志包含 seed、check20、check19、check20、clear 各步骤成功记录。
未连接、迁移或修改现有部署数据库。

## 镜像与恢复

实际构建演练为 `artifacts/delivery/agent-verify-cb0867d7fdb64a06/result.json`，构建以下镜像并通过审查/导出及配套恢复：

- `contract-agent-backend:stage11`：`sha256:3e08237cd0045cbd8b209387a38eb40cf283b10c0299f957d89242a7d4dd52e4`。
- `contract-agent-frontend:stage11`：`sha256:8aefdc0f285e436e4a951e2100f0b7ce5c2c145fb4fcac3d49e93f5bce1aa4b4`。

随后在同一应用镜像上扩展验收脚本，对 Histogram sum/count 做精确对账；
最终证据为 `artifacts/delivery/agent-verify-73f34edce56347af/result.json`，此轮显式复用镜像，`build_skipped=true`。
本轮源码清单摘要为 `da840a86b348175d551d0716f1450f9c3191e5c88d1867406bb21917899b9cee`；测量时 HEAD 为 `adbcb3f` 加本阶段工作区变更。

首个任务时间与真实 worker 指标：

| 项目 | 数值 |
| --- | --- |
| 本轮入队（UTC） | 2026-10-29T03:02:04.530062Z |
| 首次领取 | 2026-10-29T03:02:04.706484Z |
| 终态事务时间 | 2026-10-29T03:02:04.823688Z |
| 首次排队 sum / count | 0.176422 秒 / 1 |
| 本轮完成 sum / count | 0.293626 秒 / 1 |

恢复后已完成任务的四个时间/轮次字段保持不变；恢复的排队任务形成新的完整时间线。
新 worker 进程的 Histogram 重新产生，首次排队与完成 sum/count 仍与对应数据库时间线匹配。
`job_metrics_match_database=true`、`restored_job_metrics_match_database=true`、`source_unchanged=true`、
`restore_passed=true`、`cleanup_errors=[]`。全部临时项目容器、卷与网络已检查无残留。

Prometheus 观测不是所有任务的精确计数账本；本次验证证明正常提交及恢复路径数值一致，
不把进程崩溃时可能丢失的观测、未知历史数据或清扫死信冒充完整分布。
远端交付仍以 PR 最新提交实际构建、测试和恢复的结果为准。

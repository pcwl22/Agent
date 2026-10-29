# 任务运行观测验收（2026-10-29）

本阶段实施范围与指标口径见[运行观测说明](../../job_observability.md)。

## 本地回归

- 核心后端：850 passed / 90 skipped，覆盖率 75.40%。
- 全新隔离 PostgreSQL：938 passed / 2 skipped；跳过项为未配置 Milvus。
- 定向时间/指标/健康/重试/调度/交付回归：69 passed / 7 skipped；额外指标数值对账检查 20 passed。
- mypy：55 个文件；Ruff 与 diff 检查通过。
- promtool 3.5.0：15 条规则格式通过，8 组规则测试通过。工具镜像摘要固定为 `sha256:63805ebb8d2b3920190daf1cb14a60871b16fd38bed42b857a3182bc621f4996`，不加入应用镜像。

原始日志保留于 gitignored 的 `artifacts/stage11-core-current.log`、`artifacts/stage11-postgres-current.log`，
告警测试输入为 `deploy/monitoring/job-alerts.test.yml`。

## 旧库迁移往返

只对工具新建的 PostgreSQL 容器执行：迁移到 `20261001_0019`，插入带默认租户的旧任务，
升级至 `20261029_0020`，确认四个新增字段为空且任务状态/尝试次数不变；
降级至 19 后任务仍存在，再升级至 20 后空值仍保留。清除该合成测试行后执行全部后端回归。
日志包含 seed、check20、check19、check20、clear 各步骤成功记录。
未连接、迁移或修改现有部署数据库。

## 最终镜像与恢复

最终代码实际构建并验收的证据为 `artifacts/delivery/agent-verify-0cabd4b8f13048e4/result.json`，
`build_skipped=false`，后端/前端镜像分别为：

- `contract-agent-backend:stage11-current`：`sha256:4fae84a9515f64545cf31f91166e34a5ce523cdee52a21f459c543be56eeebe2`。
- `contract-agent-frontend:stage11-current`：`sha256:a0d1172aca201d58be3b60ff41a4f4e8822af02c54be3da1aebab36f03980fd8`。

源码清单摘要为 `4029ec0b44e1d8dcf0df96ba9a5e8d06e51b6d568c1b72a3b146dbd29db919d5`；
演练时 HEAD 为 `f7a0b16` 加兼容适配器提交时序修复，清单在运行前后保持不变。

首个任务时间与真实 worker 指标：

| 项目 | 数值 |
| --- | --- |
| 本轮入队（UTC） | 2026-10-29T03:19:29.521886Z |
| 首次领取（UTC） | 2026-10-29T03:19:29.706113Z |
| 终态事务时间（UTC） | 2026-10-29T03:19:29.825096Z |
| 首次排队 sum / count | 0.184227 秒 / 1 |
| 本轮完成 sum / count | 0.30321 秒 / 1 |

恢复后已完成任务的四个时间/轮次字段保持不变；恢复的排队任务形成新的完整时间线。
新 worker 进程的 Histogram 重新产生，首次排队与完成 sum/count 仍与对应数据库时间线匹配。
`job_metrics_match_database=true`、`restored_job_metrics_match_database=true`、`source_unchanged=true`、
`restore_passed=true`、`cleanup_errors=[]`。全部临时项目容器、卷与网络已检查无残留。

附加兼容分支测试确认：旧适配器写入终态失败时，不发布已完成样本；执行中 Gauge 回到 0。
首次实际构建 `agent-verify-cb0867d7fdb64a06` 和对账扩展 `agent-verify-73f34edce56347af` 为本阶段早期记录，
最终验收使用上面的重新构建结果，不将复用镜像冒充最终构建。

Prometheus 观测不是所有任务的精确计数账本；本次验证证明正常提交及恢复路径数值一致，
不把进程崩溃时可能丢失的观测、未知历史数据或清扫死信冒充完整分布。
远端交付仍以 PR 最新提交实际构建、测试和恢复的结果为准。

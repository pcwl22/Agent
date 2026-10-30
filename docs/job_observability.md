# 任务时间、队列快照与 worker 观测

## 时间口径

任务的一轮处理从入队开始，到成功、失败或死信终态结束。自动重试属于同一轮；
人工从死信重新入队开启新一轮，任务 ID、原始创建时间和累计尝试次数继续保留。

| 字段 | 含义 | 自动重试/租约重领 | 人工重新入队 |
| --- | --- | --- | --- |
| `created_at` | 原始任务创建时间 | 保留 | 保留 |
| `enqueued_at` | 当前轮入队时间 | 保留 | 设为重新入队时间 |
| `first_started_at` | 当前轮首次领取时间 | 保留 | 清空，下一次领取时填写 |
| `completed_at` | 当前轮终态事务内记录的时间 | 等待重试时为空 | 清空 |
| `cycle_attempts` | 当前轮领取次数 | 每次领取递增 | 重置为 0 |
| `attempts` | 累计领取次数 | 递增 | 保留，增加可用尝试额度 |

例如：10:00 入队，10:01 首次领取，10:02 超时，10:03 重试，10:04 成功：
首次排队 1 分钟，本轮完成 4 分钟，`cycle_attempts=2`。10:02–10:03 的等待属于重试等待，
不会再记录一个“首次排队”样本。死信人工重新入队后，下一轮使用新的入队时间；
API 服务的 `job.requeued` 审计保留 `previous_cycle` 时间字段。

PostgreSQL 在领取/owner 保护的终态更新中记录时间；报告、终态及关键审计继续共用事务。
`completed_at` 是事务内的时间，不是 WAL 的精确提交时刻；只有事务成功返回才记录完成分布。
旧 owner 的拒绝写回不产生完成样本。JSON/内存适配器使用同样的轮次语义，并保留进程内租约保护。

历史记录缺失的时间保持空值。尚未开始过的旧任务可在首次领取时使用已有 `created_at`；
已重试但没有轮次信息的旧任务不补造首次开始时间和轮次。无时区的历史时间不参与耗时分布。

## 指标定义

| 指标 | 用途/口径 |
| --- | --- |
| `job_first_queue_duration_seconds` | 当前轮入队至首次领取；每轮首次领取记录一次，按 tenant_id 分类 |
| `job_cycle_duration_seconds` | 当前轮入队至已提交终态；按 tenant_id、终态 status 分类 |
| `job_processing_duration_seconds` | 原有每次尝试的服务处理耗时，可能包含辅助处理，不等同于本轮总完成时间 |
| `job_retries_total` | 原有自动重试计数 |
| `job_queue_size` | 原有 queued/running/dead_letter 状态总数 |
| `job_queue_eligible` | 当前可领取任务数，包含尚有尝试额度的过期运行租约 |
| `job_queue_deferred` | 尚有尝试额度、但 `next_run_at` 尚未到期的 queued 任务数 |
| `job_queue_active_running` | running 且租约未过期的任务数 |
| `job_queue_expired_running` | running 且租约过期或缺失的任务数，可能需要重领或死信清扫 |
| `job_queue_oldest_eligible_age_seconds` | 最老可领取任务从再次可领取时起的等待秒数；空队列为 0 |
| `job_queue_snapshot_timestamp_seconds` | 最近成功队列快照的数据库时间；worker 启动时 0 表示尚未采集 |
| `job_queue_snapshot_errors_total` | 队列快照读取/发布失败次数 |
| `worker_last_poll_timestamp_seconds` | 本进程最近成功领取查询的时间；空队列查询也更新，查询失败不更新 |
| `worker_inflight_jobs` | 本进程尚未提交终态的执行中任务数；成功提交后结束，清理/Canary 不继续占用 |
| `worker_lease_heartbeat_timestamp_seconds` | 本进程最近确认的领取/续租时间 |
| `worker_lease_heartbeat_failures_total` | 续租异常或续租被拒绝，reason 为 error/ownership_lost；被拒绝不直接等于业务失败 |

首次排队包含 worker 启动等待，不包含合同上传到创建任务之前的时间。
初始入队沿用 API 的任务创建时钟，人工重新入队与领取/终态由数据库记录；跨主机运行需同步时钟。
耗时指标将负时间差钳制为 0，不能据此证明存在时钟偏差时的实际等待为 0。
可领取年龄以 `next_run_at`、本轮入队时间或原始创建时间为起点；运行租约过期后从过期时间计算。
正常退避不计入可领取积压。无剩余尝试额度的记录不会被错误计入可领取量。

分布是进程内、尽力观测的 Prometheus 样本。进程在提交后、计数前崩溃会丢失样本，
清扫过期任务形成的死信也不回放历史完成分布。进程重启不会回放已完成任务；
因此不能用 Histogram 的 `_count` 对账所有任务总量。持久化字段、任务状态和审计才是对账依据。

指标标签不包含任务 ID、文件名、合同正文或随机 worker ID。每个 worker 抓取目标使用不同的
`instance`；通过现有任务/请求标识在结构化日志与授权接口中定位单个任务。

## 多 worker 聚合与采集

每个 worker 的队列 Gauge 是同一租户数据库的快照。两个 worker 都报 5 个待处理任务，
不能加成 10。示例 recording rule 对仍存活、且在新鲜度窗口内的快照按租户取 `max`。
不同 worker 采样时刻可能不同，结果是保守近似值，不是跨进程同一时刻的事务快照。

全部快照过期时，聚合结果缺失，代表“未知”；采集失败保留旧值，不发布假的空队列或新鲜时间。
进程内的 inflight、计数器和 Histogram 则可以在去除重复抓取后按实例聚合。
本例面向单个监控环境；跨环境共用 Prometheus 时需要额外的环境/集群标签和聚合隔离。

worker 指标从受控网络抓取其独立 metrics 端口，生产和验证 Compose 均不映射该端口到宿主。
backend 的 `/metrics` 继续要求显式监控凭证，Nginx 的 `/api/metrics` 继续返回 404。
接入监控时配置 `job_name: contract-worker`、唯一目标地址和相应网络访问控制。

可查看：

```promql
# 各租户首次排队 p95（秒）；不能用它代替端到端完成时间。
histogram_quantile(0.95, sum by (le, tenant_id) (
  rate(job_first_queue_duration_seconds_bucket{job="contract-worker"}[10m])
))

# 各租户成功任务的本轮总完成时间 p95（秒）。
histogram_quantile(0.95, sum by (le, tenant_id) (
  rate(job_cycle_duration_seconds_bucket{job="contract-worker",status="succeeded"}[10m])
))

# 需要先加载示例 recording rules；不会将同一队列重复相加。
contract_agent:queue_eligible:max
```

## 告警示例与验证

规则位于 [job-alerts.example.yml](../deploy/monitoring/job-alerts.example.yml)，
测试位于 [job-alerts.test.yml](../deploy/monitoring/job-alerts.test.yml)。
顶部四个 recording rule 是可配置阈值：最老可领取年龄 300 秒、快照新鲜度 120 秒、
空闲轮询间隔 120 秒、运行中续租停滞 120 秒。它们仅为演示值，需结合轮询周期、租约、
长任务时长及业务目标调整；不是已经承诺的生产 SLO。

加载前设置抓取 job、阈值和可访问的 runbook URL，再接入现有通知路由。
长任务期间可能没有新的领取查询，因此 worker 健康告警按进程汇总 inflight 和续租时间：
有运行中任务且心跳新鲜时，不触发空闲不轮询告警。

规则使用 Prometheus 的[向量匹配](https://prometheus.io/docs/prometheus/latest/querying/operators/)与
[告警持续条件](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)。
已使用 promtool 3.5.0 校验 15 条规则，执行 8 组[规则单元测试](https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/)，
覆盖新鲜/过期快照去重、退避、长任务心跳、停摆、目标失联、死信增长和连接池超时。
CI 和 Release Quality 使用固定镜像摘要运行同一规则测试。

```powershell
docker run --rm --mount "type=bind,source=E:/Agent/deploy/monitoring,target=/rules,readonly" --workdir /rules --entrypoint /bin/promtool prom/prometheus@sha256:63805ebb8d2b3920190daf1cb14a60871b16fd38bed42b857a3182bc621f4996 test rules job-alerts.test.yml
```

## 定位与恢复

### queue-waiting

确认快照新鲜且有可领取任务；按租户查看最老任务、提交速率、worker 服务顺序和单次处理耗时。
比较整批/quantum 调度及长短任务分布，再决定增加 worker 或调整参数。扩容前核实总数据库连接预算。

### snapshot-stale

查看采集错误计数、数据库池超时、抓取目标及 worker 日志。单个长切片可能延后队列采样；
结合 inflight 和续租判断进程是否仍工作，不能单凭快照过期判定进程死亡。
按实际长任务耗时设置新鲜度窗口，必要时安排独立的队列采集；数据恢复前面板应显示未知。

### worker-stalled

先看 `up`。目标失联时核实容器进程和受控网络；目标存活时区分空闲轮询停滞与运行中续租停滞。
查看数据库连通性、租约 owner/到期时间、解析或模型调用状态，恢复依赖后使用既有重领/重试流程。
有新鲜心跳的长任务继续观察执行进度；提交完成后的辅助处理阻塞会表现为后续轮询停滞。

### dead-letters

通过授权租户接口检查错误类型、累计尝试与本轮时间，确认是持续失败还是预期注入/数据问题。
修复原因后使用人工重新入队接口；它会保存上一轮时间审计并开启新轮，保留原始任务与累计尝试。

### database-timeouts

检查连接池等待、活跃连接、长事务和数据库可用性；按 worker 进程数累计连接池上限。
先恢复数据库或减少竞争，再复测排队时间。readiness 现在执行轻量只读规则 revision 查询，
连接池对象存在不再被单独作为健康依据；liveness 保持独立，探活不调用付费模型。

## 迁移、恢复与验收

先迁移至 `20261029_0020`，再运行对应版本 API/worker。四个新增字段均可空，不回填未知历史时间。
降级只移除新增时间字段，保留任务和原有状态；需配对使用支持旧 schema 的应用镜像。
新旧 worker 混跑期间的时间统计可能不完整，验收使用同版本 API/worker。

交付工具现在校验真实 worker 的首次排队/完成分布、轮询、续租和快照时间；
数据库/文件配套恢复后，原已完成任务时间保持不变，原排队任务形成有效时间线，指标重新产生。
既有 metrics 鉴权、owner/CAS、审计事务、重试、JSON 重建实例、隔离 PostgreSQL 和失败清理继续验证。

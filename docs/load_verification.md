# 多租户隔离负载验证

安装锁定的开发依赖并启动 Docker 后，在工作区执行：

```powershell
.\.venv\Scripts\python.exe -m scripts.verify_load
```

工具实际构建前后端镜像，复用交付验收的隔离 PostgreSQL、API、Nginx 和共享文件卷。
每种批次配置使用三个新租户，各自持有随机 API Key；Compose 仅保存 Key 摘要。
关闭外部 LLM/RAG，通过真实 HTTP 上传和排队，先形成完整积压，再启动独立 worker。

默认比较 `--limit 10` 与 `--limit 1`，每组包含：

| 租户 | 负载 | 默认数量 |
| --- | --- | --- |
| long | 60 段合成中文合同，运行真实规则和四阶段审查 | 8 |
| short | 短合同，同样运行完整审查 | 4 |
| retry | 首次执行注入 TimeoutError，第二次运行真实审查 | 3 |
| retry | 每次执行注入 TimeoutError，第三次进入死信 | 1 |

故障探针只读挂载到验证 worker，在调用真实 `review_task` 之前注入异常；队列领取、
租约、退避、持久化、审计及最终审查均走产品代码。探针不进入生产镜像。
验证使用 0.2 秒轮询和固定 0.2 秒重试退避，不能把它当作生产默认配置。

## 指标与正确性

- `queue`：数据库任务创建到第一次开始执行的时间，包含积压和 worker 启动时间。
- `completion`：创建到最终持久化结果及处理收尾的时间，包含失败重试、退避和等待。
- `processing`：各次尝试的执行耗时之和，不含任务之间的等待；探针写入和测量也有开销。
- `first_service_ms`：相对本组第一条任务开始执行，各租户首次得到服务的时间。
- `first_service_spread_ms` 与 `max_consecutive_attempts`：后续租户的首次服务延迟，以及连续处理同一租户的最长尝试数。它们用于观察调度，不能证明任意工作负载下的公平性。
- `drain_seconds`、`jobs_per_second`：首次执行至最后一次执行结束的积压处理时间及吞吐，不包含上传与启动。
- `failed_attempt_rate` 包含受控注入的预期失败；`expected_dead_letters` 单独列出。错误状态、丢任务、重复尝试、错误重试次数及超时都使验收失败，不能将其混入成功率。
- 每份成功报告校验源文件摘要和四个 Agent 完成状态；跨租户任务/报告读取必须返回 404，合同列表必须只包含本租户任务对应的合同。

每个分布记录样本数、中位数、最近秩 p95 和最大值。小样本 p95 经常等于最大值。
默认仅为合成文本、小规模单 worker 验证；生产 PDF、OCR、外部模型、持续流量及容量 SLO 需另外测量。

## 复测与证据

```powershell
# 缩小工作量检查流程
.\.venv\Scripts\python.exe -m scripts.verify_load --long-jobs 4 --short-jobs 2 --retry-jobs 1 --long-clauses 20

# 显式复用镜像，并交换测量顺序，检查冷启动和缓存对结论的影响
.\.venv\Scripts\python.exe -m scripts.verify_load --skip-build --backend-image <后端镜像> --frontend-image <前端镜像> --batch-limits 1 10

# 保持每租户每批总额度为 10，批次内每处理一个任务切换租户
.\.venv\Scripts\python.exe -m scripts.verify_load --batch-limits 10 --tenant-quantum 1
```

默认输出 `artifacts/load/agent-verify-<随机值>/result.json`，包括参数、源码清单摘要、
镜像 ID、每次尝试记录、每租户分布及清理结果。`--skip-build` 必须显式提供两个镜像，
未附凭据时只说明测量所给镜像，不能证明镜像包含当前工作区代码；附加 `--build-receipt` 可在启动前核对实际构建的源码和镜像身份，见[构建说明](build_verification.md)。测量期间不要编辑源码或提交新 HEAD。
源码变化、工具错误或清理失败返回非零；证据保留，临时容器、网络和卷仍尝试清理。
工具不接受部署 URL、已有数据库、外部项目名或现有数据卷。
清理会覆盖全部 Compose profile，并按项目标签检查容器、卷和网络均无残留；任何残留都使结果失败。

比较时使用相同源码与镜像、相同负载及 worker 数量，保留每轮原始结果；先看正确性和
等待时间，再比较吞吐。只有可重复的测量结果才用于调整调度参数或实现。

`--tenant-quantum` 是 worker 的可选切片额度，不改变 `--limit` 的每租户每批总上限。
同一批次中按租户轮转，额度用完或暂时无可领取任务后退出本批次，再等待轮询间隔。
未提供此参数时继续使用原来的整批调度；正在执行的单个长任务仍不可抢占。


## 阶段 12：格式、持续到达与多 worker

当前工具输出 `contract-agent-load/v2`。默认仍是三个租户的 TXT 积压；新增参数为：

| 参数 | 含义 |
| --- | --- |
| `--tenants 10 --workers 2` | 3–50 个新租户、1–8 个独立 worker；每个 worker 私有指标端口不映射到宿主 |
| `--formats txt pdf docx` | 轮换生成中文文本、可抽取文本的分页 PDF 和 DOCX，经过真实上传及产品解析 |
| `--arrival-rate 0.5 --duration-seconds 120` | 预定提交速率与时长；0 表示先入队再启动 worker |
| `--submit-concurrency 4` | 有界发送线程；记录预定时间、实际发送偏差和请求耗时，客户端饱和不能冒充服务容量 |
| `--processing-delay 3` | 在真实审查生成结果后注入延迟，保持续租；该时间计入完成耗时 |
| `--pool-size 4` | 每进程池上限；报告累计服务池预算并检查数据库连接余量 |
| `--sample-seconds 10` | 采样数据库队列、文件占用、容器 CPU/内存/I/O 和连接数的间隔 |
| `--fault worker-restart` | 暂停一个仍持有结果的 worker，等待其他 worker 在租约过期后重领并完成，恢复旧进程、检查旧 owner 写入拒绝，再重启它 |
| `--fault database-outage --fault-seconds 3` | 暂停新建 PostgreSQL 的短时不可用场景；恢复后检查 worker，启动已退出的进程 |
| `--fault-after-seconds 1800` | 持续到达开始后延迟触发故障；必须搭配故障类型，且小于到达窗口 |

故障场景要求 `--processing-delay >=3`；worker 重领要求至少两个 worker；短时数据库不可用小于租约时间的一半。
默认租约为验证用的 12 秒，不修改生产配置。worker 探针和数据库取证脚本只读挂载，不进入生产镜像。
暂停 worker 与直接杀死进程不同：本场景刻意保留旧进程结果以验证 fencing，不能当作所有崩溃模式的覆盖证明。

```powershell
# 三种真实格式冒烟；实际构建镜像
.\.venv\Scripts\python.exe -m scripts.verify_load --batch-limits 10 --formats txt pdf docx --long-jobs 2 --short-jobs 2 --retry-jobs 1 --long-clauses 20

# 持续到达；分别以相同参数测 1/2 worker、整批/quantum=1
.\.venv\Scripts\python.exe -m scripts.verify_load --batch-limits 10 --tenants 10 --workers 2 --formats txt pdf docx --arrival-rate 0.5 --duration-seconds 120 --processing-delay 3 --tenant-quantum 1

# 多 worker 旧 owner 恢复与重启
.\.venv\Scripts\python.exe -m scripts.verify_load --batch-limits 10 --tenants 20 --workers 4 --formats txt pdf docx --long-jobs 1 --short-jobs 1 --retry-jobs 1 --long-clauses 20 --processing-delay 3 --fault worker-restart
```

验收分母是 HTTP 明确返回的已接收任务。每个响应独立保留；拒绝、传输错误和结果不确定分别记录，
不会重发有可能已经提交的请求。当前正确性演练要求计划提交全部接收，任何拒绝或不确定都会使整轮失败；
失败证据仍保留已接收 ID，不能仅按成功子集宣布通过。

最终通过 runtime 角色、逐租户 RLS 视图读取持久化任务、报告与审计，核对接受 ID 集合、终态、
尝试数/重领数、时间线、唯一报告及两类成功审计。每份报告还核对源二进制 SHA-256、抽取文本与四阶段完成状态。
允许安全重算，明确区分 discarded 尝试与有效结果；不承诺只执行一次。

v2 排队及完成分布使用数据库 `enqueued_at`、`first_started_at`、`completed_at`；处理耗时是各次探针区间总和，
故障暂停时间也在区间内。历史 v1 的 `summarize` 函数只用于已有证据兼容，不再驱动 CLI 测量。
吞吐窗口从最早入队到最后终态，包含启动等待/重试/故障，与 v1 的纯 drain 窗口不同，不能直接比较。

输出包含每租户和每文件格式的 p50/p95/最大值、最差租户、worker 实际参与次数、队列时序、采样资源、
连接池 `get_stats()` 和经鉴权抓取的进程指标。`db_transaction_duration_seconds` 包含连接获取与事务，不等于纯池等待；
纯池等待使用每次尝试的 `pool_stats.requests_wait_ms` 等原始统计。重启会清空进程累计值，不能跨重启直接相减。
文件占用是本次临时项目的累计值，多批次场景包含先前已完成上传及预期死信载荷。资源采样与解析都会增加测量开销。

固定源码后顺序运行可比较的场景，禁止同时跑其他压力测试。短场景验证工具与故障路径；
本机 20/60 分钟持续负载及中途 worker 故障已在[阶段 15 工程验收](archive/2026/local_candidate_validation_20261030.md)完成。
OCR、真实模型、目标部署容量与额外故障组合仍须另行执行。生产额度与默认调度不会因合成样本自动调整。

当前结果还记录实际 `database_revision`，与源码迁移 head 核对；结束时比较完整源码身份，即使文件不变但 HEAD 改变也失败。
延迟故障前和故障完成后不重复传输全部事件历史，停止 worker 后仍做完整事件与持久化对账。

本次固定参数、六组结果和证据索引见[2026-10-30 验收记录](archive/2026/representative_load_validation_20261030.md)。

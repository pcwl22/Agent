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
它只说明测量所给镜像，不能证明镜像包含当前工作区代码。测量期间不要编辑源码。
源码变化、工具错误或清理失败返回非零；证据保留，临时容器、网络和卷仍尝试清理。
工具不接受部署 URL、已有数据库、外部项目名或现有数据卷。
清理会覆盖全部 Compose profile，并按项目标签检查容器、卷和网络均无残留；任何残留都使结果失败。

比较时使用相同源码与镜像、相同负载及 worker 数量，保留每轮原始结果；先看正确性和
等待时间，再比较吞吐。只有可重复的测量结果才用于调整调度参数或实现。

`--tenant-quantum` 是 worker 的可选切片额度，不改变 `--limit` 的每租户每批总上限。
同一批次中按租户轮转，额度用完或暂时无可领取任务后退出本批次，再等待轮询间隔。
未提供此参数时继续使用原来的整批调度；正在执行的单个长任务仍不可抢占。

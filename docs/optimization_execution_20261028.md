# 分阶段优化执行计划

更新时间：2026-10-30。此文是当前任务入口；[旧计划](optimization_plan_20261026.md)保留历史记录。

## 已有基础

- 验证实验已迁出 `app/`，顶层 `verification/` 使用独立依赖锁和 CI job。
- PostgreSQL 实现按聚合拆分，通过 `store.views` 与 Protocol 暴露接口。
- 规则页面和 CSS 已拆分，已有行为与视觉回归。
- CI 已启用 mypy，并要求产品代码覆盖率不低于 70%。覆盖率门槛不等同于本次实测覆盖率。

## 阶段与验收

| 阶段 | 状态 | 工作 | 验收条件 |
| --- | --- | --- | --- |
| 1：测试保护与文档基线 | 已完成 | 修复边界检测；覆盖直接、子模块、相对导入及嵌套目录；修正 README 目录与计划入口 | 禁止依赖能被检出，合法及相似前缀导入通过，相关回归通过 |
| 2：服务类型与依赖 | 已完成 | review_jobs、job_execution、reports、rules、iterations 纳入 mypy；收紧 Store/Agent/Actor；运行资源工厂与 FastAPI 包装分离 | 关键服务接口受类型检查，共享工厂身份与注入状态得到验证，产品后端回归通过；PG 验证仍属阶段 5 |
| 3：审查职责拆分 | 已完成 | 阶段实现迁至 review/；agent.py 保留装配、入口与兼容委托；收紧 ContractState 核心字段 | 12 个旧新场景输出一致，降级、快照与内存恢复回归通过；PG 恢复仍属阶段 5 |
| 4：存储与部署边界 | 已完成 | 分离 JSON/内存存储；精简镜像脚本；明确共享文件、备份与清理要求 | 存储契约、打包、镜像构建及隔离容器链路通过 |
| 5：交付与性能 | 本地验收已完成 | 核实 PR/CI；同一工作区运行 PG、E2E、视觉和镜像验证；建立隔离性能基线 | 结果、源码清单、镜像身份与限制已记录；后续提交交付见阶段 6 |
| 6：交付收口 | 已整理提交；远端状态见 PR | 代码与文档分开提交，更新 PR 并重跑远端检查 | 使用 PR 最新 HEAD 的检查结果，不能引用旧提交的成功状态 |
| 7：验证流程固化 | 本地通过；已接入 CI | 一键构建、隔离审查/导出、配套恢复、证据与失败清理 | 真实 Docker 验证通过，核心回归 804 passed / 84 skipped，6 项工具回归通过 |
| 8：部署恢复自动化 | 本地通过；远端状态见 PR | Nginx 动态解析后端；强制后端换 IP 验证自动恢复 | 前端容器和 Nginx worker 不变、无 reload，审查/导出及配套恢复通过 |
| 9：治理链类型扩围 | 已完成；CI 通过 | canary、feedback、real_samples、rule_baseline_repair 纳入 mypy；修复基线能力探测 | 审批、灰度、回滚、样本治理及 PostgreSQL 签名基线修复通过 |
| 10：代表性负载验证 | 已完成；CI 通过 | 固化隔离多租户负载；长合同、积压、重试与死信；批次内可选租户轮转 | 记录排队/完成耗时、错误率及首次服务延迟，复测确认收益 |
| 11：运行观测与指标口径 | 已完成；CI 通过 | 持久化时间语义、队列等待/完成指标、worker 状态与告警示例 | 重试/并发/重启口径正确，能够区分积压、退避与 worker 停摆 |
| 12：代表性负载与多 worker | 本机短窗口及 20/60 分钟验证通过；目标环境待执行 | PDF/DOCX、持续到达、多 worker 及故障恢复 | 已接收任务无丢失、有效报告无重复、隔离与清理通过 |
| 13：异步队列背压 | 本地验收通过；远端状态见 PR | 租户额度、并发安全准入、幂等及前端重试提示 | 并发不超额，重试不重复占额或泄漏载荷 |
| 14：CI 与构建效率 | 已完成；CI 通过 | 冷/热缓存对照、全空 builder 导入、凭据绑定和 CI 去重 | 冷构建可用，热缓存命中且质量门禁保留 |
| 15：发布候选验收 | 本机工程验收完成；正式条件待补齐 | 固定提交/镜像、长时隔离验证；随后真实 holdout 和目标环境验收 | 真实数据、质量门禁及目标环境验证齐备 |
| 真实 holdout | 需外部条件 | 数据负责人提供获准使用的合同，独立标注和复核，执行发布评估 | 来源可追溯、未参与调优、通过数据与发布门禁 |

前五阶段工程估算 8–12 个工作日。holdout 的数据和人员准备不计入该估算。
阶段 5 的远端状态与实际性能须在执行时核实，不能以旧文档中的分支或测量数字代替。

## 本轮改动

- 架构导入检查修正字符串与元组比较错误，递归检查嵌套模块，并解析相对导入及 `from app import storage` 形式。
- 存储访问边界检查同步改用递归遍历，后续增加子包仍受检查。
- `review_jobs` 的存储参数使用 `StoreWithViews`，上传参数使用 `UploadedContract`，载荷清理回调使用显式函数签名；该服务已纳入默认 mypy 范围。
- `job_execution` 的任务执行、重试调度、载荷清理和队列指标接口使用 `StoreWithViews`，并纳入默认 mypy。
- 保留适配器能力探测和现有幂等、死信重试、审计及载荷清理逻辑。
- README 修正实验模块位置并去除易过期的测试数量；旧计划保留历史，指向此文。

### 第二阶段执行记录

- reports、rules、iterations 的存储参数使用 `StoreWithViews`，报告与迭代服务的身份参数使用 `ActorContext`。
- 新增 `ports/review.py`，用 `RuleEngineOwner` 和 `ContractReviewer` 约束规则、迭代、同步报告与任务执行所需的 Agent 能力。
- `_rules_view` 返回明确的 `RuleStoreView`，规则服务内部的方法调用同样受检查。
- 将单例、连接池工厂、租户 Agent 缓存及测试注入状态迁至 `app/runtime.py`；dependencies 只提供 HTTP 租户绑定与公开工厂的同对象导出。Worker、评估及服务 helper 改用 runtime。
- 测试通过公开 setter 注入 Store/Agent；新增工厂对象身份、跨入口注入一致性与禁止服务导入 HTTP 装配模块的回归保护。
- 保留旧公共入口的默认资源回退，回退只访问 runtime。适配器可选能力仍保留运行时探测；真实样本、灰度、反馈等其他服务的全面类型扩围作为后续增量。

## 验证记录

### 第三阶段执行记录

- 新增 `app/review/`：document、clause、risk、report 分别实现阶段逻辑，findings 负责聚合、角色调整与整改建议，execution 负责计时、trace 与显式降级。
- `ReviewContext` 声明阶段所需能力；阶段模块不导入 orchestrator、runtime 或 HTTP 装配层，边界测试防止依赖倒置。
- `agent.py` 保留同步/任务入口、图装配与薄委托方法，已有节点名、checkpoint 键、静态合并入口和解析测试接缝保持兼容。
- `ContractState` 的条款、trace、发现、角色、规则快照、汇总、报告以及检索分组使用具体类型；扩展元数据仍允许动态字段。
- 新增跨实例本地恢复回归：失败后不重复解析/切分，完成后即使输入文件移除也直接读取 checkpoint 报告。已有 PG 恢复用例保留，未配置 PG 时跳过。
- 对 Git HEAD 中迁移前实现与当前实现运行 12 场景对照：3 个视角 × 正常、LLM 失败、规则失败、合并失败。排除报告 ID、时间戳和耗时，完整报告内容一致；一次性对照结果位于 gitignored 的 `artifacts/phase3-equivalence.json`。

本轮验证：

- mypy：43 个文件，0 错误，包含阶段实现、状态、Agent 节点及 orchestrator。
- 产品后端回归（`tests --ignore=tests/verification --allow-missing-postgres`）：791 passed / 84 skipped；随后新增阶段依赖边界检查，最终架构、工作流、执行完整性、RAG 与分类定向回归 59 passed / 4 skipped。
- 第一阶段定向回归记录：架构、存储接口、存储视图、任务重试与持久化测试 83 passed / 2 skipped。
- `app/` 与 `tests/` 通过 CI 使用的 Ruff 规则；`git diff --check` 通过。

测试临时文件使用工作区 `artifacts/`，避开系统临时目录权限限制。未配置独立 PostgreSQL，跳过的测试不计为通过。

上述检查不代替 PostgreSQL 集成、真实模型、端到端、视觉、镜像或发布评估。

### 第四阶段执行记录

- 将 JSON 与内存存储分别迁至 `repositories/local/json_store.py` 和 `memory_store.py`，共享报告投影、租约及任务状态转换位于 common.py；`app/storage.py` 保持旧导入路径和类对象导出。
- 不改变本地磁盘目录和 JSON 格式。新增共用行为测试，验证报告 revision、读取隔离、进程内并发领取、非 owner 续租/提交拒绝，以及 JSON 重建实例后的持久化读取。
- 层级检查新增对 `app.repositories` 的限制，避免上层绕过接口直接依赖新适配器。
- Dockerfile 仅复制 runtime_database、provision_tenant、repair_production_rule_baseline、ingest_knowledge 四个运行/运维脚本；apply_nltk_patch 仍用于构建。移除实验探针和发布准备脚本的整体复制。
- 新增打包回归，按 Dockerfile 的 COPY 输入构建临时 Python 布局，在没有源码工作区和实验包的目录内导入 API/worker、列出 Alembic heads，并验证四个 CLI 的帮助入口。这是文件布局检查，不代表镜像启动成功。
- production.md 明确镜像脚本清单、共享文件路径和单进程 JSON 使用边界；backup_restore.md 增加数据库/文件配套快照、隔离恢复、凭证恢复和载荷清理规则。

第四阶段验证：

- 产品后端：798 passed / 84 skipped。
- mypy：48 个文件，0 错误；Ruff 与 `git diff --check` 通过。
- 基础及本地 RC Compose 均通过 `config --quiet`；使用 `.env.example`，并显式提供测试镜像名 `BACKEND_IMAGE=contract-agent-backend:phase4-check`。
- 第四阶段首次检查时 Docker 未运行；用户重启 Docker 后已在第五阶段补完镜像及隔离容器验证。未执行生产备份、恢复或清理。

### 第五阶段执行记录

完整证据见[优化交付验证记录](archive/2026/optimization_delivery_validation_20261028.md)。

- Docker 29.8.2 可用，前后端新镜像构建成功；原有服务保持运行。
- 独立 PostgreSQL：880 passed / 2 skipped；两项 Milvus 集成随后在独立 Milvus/etcd/MinIO 栈补跑通过。
- 核心覆盖率 74.73%（798 passed / 84 skipped），通过 70% 门槛；验证实验 911 passed / 3 skipped。
- 锁文件安装后，前端 build、102 项单元测试、26 项 E2E 与 12 项 Windows 视觉回归全部通过。
- 真实容器完成上传、独立 worker 审查和多格式导出。数据库/文件配套恢复后，排队任务继续完成、已完成 checkpoint 可复用，报告导出通过；将 Nginx 重载纳入恢复流程后再次全流程通过。
- 已记录单份合成合同及 1/4 并发、每档 100 次查询的本机性能基线；不将该测量视为生产 SLO。
- 临时项目容器、网络、卷均已清理，保留镜像及 gitignored 证据。当前工作区由 HEAD 加 610 文件清单摘要标识。
- 只读核实 PR #36 的已有提交检查成功，正式 governed-release-gate 为 skipped；尚未提交的本轮优化需进入远端后再次验证。

### 第六、七阶段执行记录

- `fb8e0fd` 保存完整代码重构，`0ff8d12` 保存架构及本地验收文档；关联 PR 为 [#36](https://github.com/pcwl22/Agent/pull/36)。
- `python -m scripts.verify_delivery` 与 `deploy/compose.verify.yml` 固化临时验证流程；使用随机项目、显式空 env 文件、独立数据库/卷及本地随机端口。
- 记录源码清单和镜像 ID，检查运行前后源码稳定性；命令超时、验证错误和清理失败均留下结果并返回非零。
- 工具默认实际构建镜像，已完成真实容器验证：审查/导出、排队任务恢复、已完成 checkpoint 复用、Nginx 重载和资源清理。
- 本地证据：`artifacts/delivery/agent-verify-d0ab08b24d8d4af4/result.json`，status=passed、source_unchanged=true、restore_passed=true、cleanup_errors=[]。
- 新增 6 项工具回归，覆盖失败证据、日志失败仍清理、项目清理失败仍处理恢复卷、隔离环境与超时脱敏；核心回归 804 passed / 84 skipped。
- `Release Quality / public-quality` 使用同一工具替代仅镜像构建步骤，并始终尝试上传结果和命令日志；不上传数据库备份或运行时密钥。

## 下一步

阶段 10 已完成，提交 `adbcb3f` 的 15 项远端检查通过，正式发布门禁按 PR 配置跳过。
阶段 11 本地验收通过，下一步从阶段 12 的文件格式、持续到达与多 worker 验证开始；完整任务、验收、依赖和工作量见[下一轮优化计划](optimization_next_20261029.md)。
主线为 11 → 12 → 13 → 15，阶段 14 可并行，工程估算 8–12 个工作日，不包含数据授权、人工标注/复核及目标环境准备。

### 第八阶段执行记录

- 前端使用共享 upstream zone 与 Docker DNS，`resolve` 自动刷新 backend 地址，缓存有效期 5 秒；当前锁定 Nginx 镜像实测版本 1.27.5。登录路径、普通 API 的 URI 改写及 metrics 阻断保持原语义。
- 验证工具用临时占位容器保留旧 IP，保证恢复后的 backend 在同一网络获得新 IP，检查前端容器 ID 和 Nginx worker PID 均不变，不再执行 reload；补充 IP 占位容器失败清理检查。
- 旧镜像负向对照：`agent-verify-16a6fe776c0841ab`，后端 `172.26.0.2` → `172.27.0.4`，预期在 liveness 截止时间失败，cleanup_errors=[]。
- 新镜像正向验收：`agent-verify-2deb5140b04b4924`，后端 `172.26.0.4` → `172.27.0.4`，status=passed，前端容器和 Nginx worker 保持不变，nginx_reload=false，配套恢复与源文件稳定性检查通过，cleanup_errors=[]。
- 该本机演练从重建开始到代理恢复约 32.9 秒，包含容器重建与应用启动，不等于 DNS 缓存时间，也不作为生产 SLO。
- 核心回归 805 passed / 84 skipped；工具与安全配置定向检查 51 passed；mypy 48 个文件、Ruff、diff 检查通过。所有本次临时容器、网络与卷均已清理。
- 更新运行手册：新镜像自动恢复；旧静态解析镜像继续使用手动 reload 兼容步骤。

- 首轮远端恢复检查发现，给前端动态接入第二网络后，Linux runner 的宿主访问探测不再到达 Nginx。验收拓扑已改为同一网络内保留旧 IP，保持前端网络与已发布端口不变，并显式检查端口稳定性；不放宽换 IP、无 reload 和 worker 不变的验收条件。

- 第二次远端检查揭示旧版引擎只允许在显式子网中指定占位容器 IP。工具现由 Docker 选取空闲子网，再显式配置验收 IPAM，并清理临时探测网络；不使用硬编码业务网段。新增子网选择与中断清理回归，工具/安全配置定向检查 52 passed。

### 第九阶段执行记录

- `canary`、`feedback`、`real_samples`、`rule_baseline_repair` 的存储参数改用 `StoreWithViews`，规则引擎依赖改用 `RuleEngineOwner`；Canary 审计身份改用 `ActorContext`，基线修复配置使用 `Settings`。
- 默认 mypy 扩至 52 个文件。可选事务方法仍按适配器能力探测，但绑定 Protocol 声明的方法，避免 `getattr` 让后续参数检查退化成 `Any`。
- 反馈计数使用 dataclass，原文/来源证据及 Canary 发现/观测使用 TypedDict；反馈动作与优先级复用 schema 的 Literal 类型。评估摘要回调用 Protocol 明确入参和 `EvaluationSummary` 返回值。持久化及 API JSON 格式保持不变。
- 修复基线预检在 Store 顶层探测方法的遗留问题，改为从所属聚合视图判断能力。新增仅私有实现的适配器替身及真实 PostgreSQL 回归，覆盖只读预检、签名激活、审计、重复执行保护和缺少治理能力时拒绝执行；原有 CAS 冲突保护继续通过。
- 核心回归：809 passed / 85 skipped，覆盖率 74.84%，通过 70% 门槛。隔离 PostgreSQL 回归：892 passed / 2 skipped；两项跳过均为未配置 Milvus 的集成测试，不计为通过。
- mypy 52 个文件、Ruff 与 diff 检查通过。额外负向类型样例成功检出 6 处预期错误，包括错误 Store/Agent、非法反馈动作、错误摘要回调返回值及观测字段类型。
- 本机日志位于 gitignored 的 `artifacts/stage9-core.log`、`artifacts/stage9-postgres-final.log`、`artifacts/stage9-type-contracts.log`；临时 PostgreSQL 容器已清理。验收不操作现有部署或生产规则基线。

### 第十阶段执行记录

- 新增 `python -m scripts.verify_load`，复用交付工具的镜像构建、隔离启动、源码/镜像身份和失败清理。三租户经真实 HTTP 上传并形成完整积压后再启动 worker，记录每次尝试、每租户排队/完成/处理时间、吞吐、首次服务延迟、失败尝试及预期死信。
- 测试探针只读挂载到临时 worker，不进入生产镜像；真实审查、租约、退避、审计及持久化均使用产品代码。逐份校验报告摘要和四个 Agent 完成状态，并检查跨租户任务/报告及列表隔离。
- 初始两次测量显示 limit=1 降低后续租户等待，但额外轮询使积压处理时间从约 2.6–2.7 秒增至 4.0 秒。新增可选 `--tenant-quantum`：在每租户 `--limit` 总额度内轮转，批次内不额外等待；默认整批调度保持兼容。
- 同镜像四组复测：quantum=1 将首次服务延迟从约 1.78–2.10 秒降至 0.36–0.40 秒，约降低 80%；总耗时处于 2.60–3.00 秒范围。首个 long 租户排队 p95 增加约 1 秒，短租户排队 p95 改善。详细条件、完整表格、镜像 ID 和证据见[本次负载记录](archive/2026/load_verification_20261029.md)。
- 所有负载组均为 16 个任务、21 次尝试、6 次受控失败，最终 15 成功、1 预期死信，无意外终态错误；源码稳定、租户隔离及清理检查通过。测量仅为合成文本与单 worker，小样本结论不作为生产 SLO。
- 新增额度、轮转、空队列、关机、异常清理及证据校验回归；工具与调度定向检查 26 passed。核心回归 827 passed / 85 skipped、覆盖率 74.94%；隔离 PostgreSQL 回归 910 passed / 2 skipped（未配置 Milvus）。
- worker 纳入默认 mypy，53 个文件检查通过；Ruff、diff 检查通过。当前镜像的交付/恢复演练 `agent-verify-350007b6e2a7423b` 通过，日志见 `artifacts/stage10-core-final.log`、`artifacts/stage10-postgres-final.log` 与 `artifacts/stage10-delivery-final.log`。

### 第十一阶段执行记录

- schema `20261029_0020` 新增可空 `enqueued_at`、`first_started_at`、`completed_at` 和 `cycle_attempts`，按领取及终态 owner/CAS 事务持久化；JSON/内存适配器保持相同轮次语义。自动重试保留本轮时间，人工重新入队开启新轮并审计上一轮，累计 attempts 不清零；旧记录未知时间保持空值。
- 新增首次排队与本轮总完成分布、可领取/退避/有效租约/过期租约快照及其新鲜度、worker 轮询/inflight/续租指标。共享队列快照按存活且新鲜的实例去重，失败采集不发布假的空队列。
- readiness 用轻量只读 revision 查询验证数据库，关闭临时租户视图；liveness 与付费模型调用保持独立。长任务的续租与空闲轮询停滞分开判断。
- 增加 15 条参数/记录/告警规则及 8 组 promtool 场景测试，CI/Release Quality 固定工具镜像摘要执行；规则与恢复手册见[运行观测说明](job_observability.md)。阈值为可调整演示值，不是生产 SLO。
- 本地核心回归 850 passed / 90 skipped，覆盖率 75.40%；隔离 PostgreSQL 回归 938 passed / 2 skipped（未配置 Milvus）。mypy 55 个文件、Ruff、diff 与告警规则测试通过。
- 旧库执行 19→20→19→20 往返，旧任务状态与未知时间保留；真实镜像的审查/导出和配套恢复通过。最终演练 `agent-verify-0cabd4b8f13048e4` 精确比对 Histogram sum/count 与数据库时间线，恢复前后均通过，已完成任务时间不变，资源清理无残留。
- 详细本地证据见[本阶段验收记录](archive/2026/job_observability_validation_20261029.md)。最新远端结果以 PR 当前 HEAD 为准。

- 补充旧适配器终态落盘失败保护：先确认保存成功再记录完成分布，失败不产生已完成样本。最终代码重新构建镜像并重复全量核心、PostgreSQL 与恢复对账验收。


### 第十二阶段执行记录（2026-10-30）

- 扩展隔离负载工具至可配置 3–50 租户、1–8 worker、真实 TXT/PDF/DOCX、预定速率持续到达与受控延迟；记录客户端发送偏差、进程资源、队列时序、连接数与池统计。
- 按 runtime/RLS 逐租户读取持久化时间线、报告与成功审计，已接收任务作为分母；拒绝/不确定响应保留，禁止自动重发可能已提交的请求。多 worker 分别写事件文件，区分安全重领与重复有效报告。
- 四组同镜像 60 秒持续到达对照：10 租户、0.5 任务/秒、3 秒受控结果延迟。单 worker 窗口吞吐约 0.28、双 worker 约 0.49 任务/秒；单 worker 轮转改善短租户等待但最差租户变慢，默认调度保持不变。
- 20 租户、4 worker 故障组验证真实租约重领、旧 owner 两类事务写入拒绝及重启；数据库实际暂停约 3.589 秒后全部任务安全完成。修复故障计时将准备开销错误计入暂停时间的问题，并补回归测试。
- 六组正式证据共 176 接收、170 成功、6 预期死信、240 次尝试，无丢任务或重复有效报告，全部隔离与资源后置检查通过。格式冒烟实际构建镜像，正式测量显式复用固定镜像，未把复用说成重建。
- 核心 884 passed / 90 skipped、覆盖率 75.42%；隔离 PostgreSQL 972 passed / 2 skipped（未配置 Milvus）；工具定向 42 passed，mypy 55 文件、Ruff 与 diff 检查通过。
- 条件、参数、原始证据索引与限制见[容量与恢复记录](archive/2026/representative_load_validation_20261030.md)。尚未执行 20/60 分钟稳定性、OCR、真实模型和目标部署容量验证，不能据短窗口确定生产额度或 SLO。
- 下一阶段为持久化异步准入边界和幂等额度恢复；在目标环境实测与业务目标明确前，生产额度默认兼容、显式配置。


### 第十三阶段执行记录（2026-10-30）

- 新增每租户 `queued + running` 持久化准入；退避、过期租约、自动重试持续占额，终态释放，死信人工重入队重新检查。默认上限 0，保留兼容。
- PostgreSQL 将新建与人工重入队在同一租户事务锁内串行处理；幂等重放/冲突先于额度判定。任务、合同关联、幂等与审计在同一事务，保留 RLS，不跨租户统计总量。
- 合同审查新增 Idempotency-Key，按合同作用域区分意图；429 附稳定代码和 Retry-After，前端保留文件/视角与已上传合同，手动重试不重复上传或换键。
- 内存/JSON 提供本地单实例兼容与写入回滚；启用额度但存储不支持时失败关闭。任务载荷写入/移动异常清理临时文件。
- 完整核心 910 passed / 104 skipped、覆盖率 75.70%；隔离 PostgreSQL 1010 passed / 4 skipped，前端 104、既有 E2E 26 通过；mypy 56 文件、Ruff、diff、Compose 校验通过。
- 实际构建两租户并发验收：16 请求为 4 接收、12 次 429，重启保持额度，释放后再接收 2 个并完成全部 6 个。真实浏览器拒绝/保留/手动重试及配套恢复通过，资源清理无残留。
- Release Quality 在实际交付构建后复用同镜像执行准入验收并上传单独制品。配置见[准入说明](job_admission.md)，原始证据索引见[本阶段记录](archive/2026/job_admission_validation_20261030.md)。
- 下一阶段为 CI/镜像构建冷/热缓存测量与职责梳理；长时稳定性、目标环境参数和真实 holdout 外部条件保持待验证。

### 第十四阶段执行记录（2026-10-30）

- 后端 VERSION 移到依赖安装/补丁验证层之后，前后端构建上下文采用白名单；前端测试和截图不再使镜像源代码层失效，源码 checkout 的完整测试与类型构建保留。
- 新增真实 build/load 与运行校验入口，凭据绑定 HEAD、源码字节清单及镜像 ID。配套恢复和短准入复用前核对凭据，保留真实的 build_skipped=true 与 build_verified=true，不将复用算作再次构建。
- 组件独立 OCI 缓存，依赖身份覆盖平台、Dockerfile/固定基础镜像、锁文件、补丁与校验代码；PR 只读，main 完整验收后才发布，保存和恢复使用同一路径。
- 去除 feature push/PR 双跑，以及两个应用 job 中重复的 verification 套件；七个 CI job 和独立 Release Quality 保留，最小独立 venv、PG/RLS、供应链、前端/E2E、视觉、真实用户与镜像恢复门禁继续执行。
- 原版/优化版各三组后端和前端冷/热构建，共 24 次均成功；热依赖均 3/3 命中。热墙钟中位数约从 85 秒变为 11 秒，但 registry 延迟同步显著变化，不据此宣称固定提速。原始快照逐文件核对 SHA-256，分项与全部样本保留。
- 真实失效探针确认 VERSION 不再触发后端依赖重装、前端测试不再触发应用构建；全空 docker-container builder 成功导入 Desktop 导出的缓存，两个依赖层均 CACHED，非 root/脚本白名单/补丁/依赖校验仍通过。
- 凭据绑定的恢复项目 agent-verify-7aa51b9e7d244b27 与准入项目 agent-verify-25e39633528143c5 均通过；恢复前后指标对账、两租户 4 接收/12 次拒绝及释放后 2 个接收通过，最终 6 个成功，清理无残留。
- 核心 933 passed / 104 skipped、覆盖率 75.70%；隔离 PostgreSQL 1033 passed / 4 skipped，mypy 56 文件、Ruff、diff 和文档链接校验通过。跳过项不计为通过。
- 详细条件、失败/中止尝试、源码与镜像身份、全部测量和清理证据见[本阶段记录](archive/2026/build_verification_validation_20261030.md)。最终远端检查以 PR 当前 HEAD 为准；默认分支跨 runner 热缓存需首次 main 验收后另测。
- 下一阶段为发布候选与外部条件准备；20/60 分钟稳定性、目标环境容量、真实模型和私有 holdout 仍待验证，生产额度与默认调度不变。

### 第十五阶段：本机工程验收完成，正式发布仍待外部条件（2026-10-30）

- 用户确认真实 holdout 未准备、目标环境参数未确定，先执行本机隔离工程验收。源码冻结于 `506fdac`，同一构建凭据绑定两个真实镜像 ID、软件字节清单和 `20261029_0020`；不调用真实模型，不替换现有部署。
- 长时工具增加延迟故障、实际数据库 revision 核对与完整源码身份检查；不再在无故障、触发前和恢复后反复读取全部事件历史，最终完整审计保持。
- 60 秒冒烟通过后，顺序执行 10 租户/2 worker 的 20 分钟、20 租户/4 worker 的 60 分钟。后者第 30 分钟触发 worker 暂停、真实租约重领、旧 owner 两类写入拒绝与实际重启，再完成后半个窗口。
- 三组共 4230 接收、3913 成功、317 预期死信，5819 次尝试、2 次安全重领及旧结果丢弃，无丢任务、重复有效报告或非预期终态；预期死信不计为成功。
- 两组长时窗口吞吐分别为 0.4993、0.9978 任务/秒，最差租户排队 p95 约 0.539、1.057 秒。参数和条件不同，只是固定输入点验证，不能确定最大容量或生产 SLO。
- 相同源码/镜像的配套恢复、指标/数据库对账和双租户准入通过。五个临时项目容器、网络、卷清理为 0，原有 7 个容器 ID/名称保持。恢复是独立小数据项目，不包含大数据量恢复时间验证。
- 定向 87 passed；核心 944 passed / 104 skipped、覆盖率 75.70%，隔离 PostgreSQL 1044 passed / 4 skipped；mypy 56、Ruff 通过。回归在长时负载前完成，测量期间没有编辑软件或提交 HEAD。
- [工程验收记录](archive/2026/local_candidate_validation_20261030.md)保存固定参数、分项结果和证据索引；版本化工程包含各证据 SHA-256，`formal_release_ready=false`。远端状态以 PR 最新 HEAD 为准。
- 下一步由数据负责人提供授权来源与独立标注/复核的 holdout，并确定目标资源、业务时延与真实模型预算后，再执行正式质量和目标环境验收。

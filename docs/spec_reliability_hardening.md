# 规格：可靠性与安全加固

状态：实现与最终交付回归均已完成（含 Docker PostgreSQL 集成测试）

## R6：数据库迁移测试隔离

Alembic upgrade/downgrade 测试属于破坏性验证，禁止复用长期存在的 PostgreSQL 测试库。
测试模块必须从 `TEST_DATABASE_URL` 派生唯一临时数据库，在该数据库内完成完整迁移链，
并在模块结束时终止残留连接后删除临时数据库。这样既保留 0009 对多租户同名 scope 的
防数据破坏保护，也保证重复运行测试不会受其他租户集成用例残留状态影响。

验收条件：

1. 主测试库已有多个租户的 `default` rule scope 时，迁移测试仍可重复通过。
2. 测试失败或成功后均清理仅本模块创建的临时数据库。
3. 不通过删除主测试库中的租户数据来规避 downgrade 保护。

## 目标

在不改变现有核心审查流程的前提下，补齐后台任务所有权、评估数据并发一致性、上传安全、错误脱敏、报告修改一致性和前端请求可靠性。

## 开发约束

- 每项改动先增加可复现的失败测试，再实施最小修复。
- 每个验收点必须有自动化测试或明确的构建/运行验证。
- 修改过程中发现的新问题先记录在本规格，再决定是否纳入本轮。
- 不重置或清理工作区中已有的用户改动。

## S1 后台任务租约闭环

PostgreSQL 中用户触发的任务创建、死信重试和死信删除必须与审计事件在同一事务提交。
审计链追加失败时任务保持不变；创建失败还必须删除刚写入的上传载荷。worker heartbeat 和
租约续期属于可用性观测事件，用户治理动作则必须 fail closed。

实现状态：已完成。

验收条件：

1. worker 只能更新自己持有租约的 running 任务。
2. 旧 worker 在租约失效、任务被重新领取后，不能覆盖新 worker 的状态。
3. 长任务执行期间定期续租；任务结束后停止 heartbeat。
4. 提供独立 worker 入口，支持单次执行和轮询执行。
5. 任务失败时，客户端只看到通用错误，原始异常仅进入服务端日志。
6. 生产模式可配置 API 只入队、不使用进程内 `BackgroundTasks` 执行长任务。

实现摘要：JSON、内存和 PostgreSQL store 均提供 owner 条件更新与 heartbeat 接口；审查执行期间启动续租线程，结束后停止。worker 逐个 claim 后立即执行，避免批量预领取消耗后续任务租约。`JOB_RUN_INLINE=false` 时 API 仅持久化任务与上传载荷，`python -m app.worker` 负责轮询执行，`--once` 支持单轮运行。任务状态查询优先读取持久化 store，失败响应只保留通用文案。

终态提交也受所有权与有效租约保护：heartbeat 和 owner CAS 都要求 `lease_expires_at > now`。成功报告先保存但最终 owner CAS 失败或异常时，会补偿删除孤儿报告并保留任务载荷供新 owner 重试；失败状态成功持久化后清理载荷。终态后的载荷删除采用尽力而为策略，清理异常只记录日志，不反转已经持久化的 succeeded/failed 状态。

## S2 评估与候选一致性

实现状态：已完成单进程原子性与补偿逻辑；跨进程事务仍属于已知边界。

验收条件：

1. 真实样本和规则候选使用锁内原子读改写，避免并发丢更新。
2. 规则候选只能从 open 原子转换为 accepted 或 rejected。
3. 重置评估趋势写入审计日志。
4. 在线与离线合成评估不保留相互冲突的规则 ID。

实现摘要：样本、候选和评估趋势使用锁内原子读改写；候选通过 open 到 accepted/rejected 的 CAS 转换；重置趋势写入审计；合成惩罚规则 ID 已统一。规则保存失败时执行补偿回滚，但尚不是真正的跨存储事务。

## S3 上传与错误安全

实现状态：已完成。

验收条件：

1. 上传内容以分块方式读取，超过上限立即返回 HTTP 413。
2. PDF 和 DOCX 校验真实文件签名；伪造扩展名返回 HTTP 400。
3. DOCX 校验必要 ZIP 条目、解压体积和压缩比上限；所有 parser 入口都必须执行该校验。
4. TXT 拒绝明显二进制内容。
5. 同步审查错误不向客户端返回内部异常文本。
6. 报告 trace 不持久化内部异常详情。

实现摘要：同步和异步入口共用上传校验，以 1 MiB 上限分块读取；parser 在打开 DOCX XML 之前统一校验 ZIP、必要条目、解压总体积和压缩比，上传层只负责 HTTP 错误映射；PDF 校验文件头，TXT 拒绝 NUL 字节，文件名控制字符被清理。同步审查响应、异步任务错误和报告 trace 均不暴露原始异常文本。

## S4 报告修改一致性

实现状态：已完成。

验收条件：

1. 报告区分原始内容哈希与当前内容哈希。
2. 每次条款修改更新当前哈希、更新时间和 revision。
3. 修改条款后，基于旧文本的其他自动发现不得继续表现为仍然有效。
4. finding_id 不存在时返回明确错误，不静默成功。
5. 修改历史记录原条款文本、新条款文本和报告 revision。

实现摘要：报告 schema 升级到 `1.2`，新增 `updated_at`、`current_text_sha256` 和 `modification_history`；`source_sha256` 保持不可变。条款修改会更新全文、当前哈希、时间、revision 和历史记录，并处理依赖旧条款文本的其他自动发现；未知 `finding_id` 在变更前返回错误。

## S5 前端请求可靠性

实现状态：已完成。

验收条件：

1. 所有 API 请求使用统一错误解析，非 2xx 不静默降级为空数据。
2. 请求支持超时和取消。
3. API key 不写入 localStorage。
4. 后台任务自动轮询，并在完成、失败或组件卸载时停止。
5. 前端不再声明支持 DOC，也不假定存储一定是 PostgreSQL。

实现摘要：所有请求通过统一 `request<T>()` 和结构化 `ApiError`，支持 FastAPI detail/校验错误、分类超时与 `AbortController`；409 提示刷新后重试。API Key 改存 `sessionStorage` 并清理旧 localStorage 值。后台任务自动退避轮询，在完成、失败、重新审查、替换文件、退出登录和组件卸载时停止；规则测试失败显示明确错误而不是伪装成零命中。页面初始化异步任务统一捕获错误，避免未处理 Promise rejection。

## 修改中发现的问题

- D1（已修复）：测试夹具未隔离真实 LLM 配置；当开发机存在 `DEEPSEEK_API_KEY` 时，API 测试会真实调用外部模型。默认测试现已清空 LLM API Key，并在每个测试间重置 agent 单例；只有显式集成测试可访问外部服务。
- D2（已修复 PostgreSQL 路径）：真实样本、评估趋势、规则候选、规则版本和 runtime revision 已迁移 PostgreSQL；候选采纳、版本写入和 runtime 激活使用同一事务。无数据库的 JSON fallback 仍只承诺单进程开发模式。
- D3（已修复）：统一 API 客户端不再静默返回空数组后，`RulesModelPage.vue` 的初始化/监听加载会产生未处理 Promise rejection。现已增加安全异步任务包装并映射到页面错误状态。
- D4（已修复）：批量预领取任务后串行执行会消耗后续任务租约；worker 现改为逐个领取并立即执行。
- D5（已修复）：引入独立 worker 后，API 优先返回进程内 `api_state.JOBS` 会长期返回 queued 缓存。任务查询现以持久化 store 为事实来源，内存状态只作为回退。
- D6（已修复）：报告已保存后，最终 owner CAS 返回 false 或抛出异常会留下无对应成功任务的孤儿报告。现会补偿删除该报告，同时保留任务载荷供当前或新 owner 重试。
- D7（已修复）：failed 终态成功持久化后任务载荷仍会残留。现与 succeeded 终态一样，在状态落库成功后安全清理载荷。
- D8（已修复）：仅匹配 owner 而不校验租约有效期，会允许已经过期的 worker heartbeat 或提交终态。JSON、内存和 PostgreSQL store 的 heartbeat/owner CAS 现均要求 `lease_expires_at > now`，并已通过真实 Docker PostgreSQL 集成测试验证。
- D9（已修复）：终态已成功持久化后，任务载荷删除异常不应把任务改写为 failed。载荷清理现为尽力而为操作，只记录日志，不改变终态。
- D10（已修复）：持久化 store 明确返回任务不存在时，进程内旧缓存不应继续对外返回该任务。查询现会清除对应缓存并返回 HTTP 404；只有 store 不具备任务读取能力时才允许回退内存状态。
- D11（已修复）：旧报告缺少内容版本字段时直接套用新默认值会错误标成 schema 1.2。兼容加载现将缺失 schema 的旧报告标记为 `1.1`，用 `created_at` 回填 `updated_at`，并从当前全文回填 `current_text_sha256`；新 agent 显式生成 schema `1.2`。
- D12（已修复）：前端 mutation 已由服务端成功提交，但随后 refresh 失败时，不能把整体操作映射为“修改失败”并诱导用户重复提交。现会区分提交失败与提交后刷新失败，向用户显示需要重新加载最新状态的错误。

## TDD 红绿证据

- 后台任务：首轮新增测试出现 7 个失败，最小实现后相关用例 15 个通过；随后 D4–D10 和 enqueue-only 模式均分别先用独立失败测试复现，再完成最小修复并转绿。
- 评估一致性：初始 6 个失败、1 个通过，实施原子读改写和状态转换后 7 个全部通过；评估相关回归 18 个通过。
- 上传与错误安全：初始 5 个失败、4 个通过，完成分块和内容校验后 9 个全部通过。
- 报告修改一致性：初始 2 个失败、7 个通过，schema 1.2 和修改闭环完成后 9 个全部通过；D11 的旧报告兼容场景先以失败测试复现，再修复转绿。
- 前端统一请求：新增 API 测试初始 3 个失败，实施后前端套件 21 个通过且生产构建通过；D3 的安全异步包装测试先因模块不存在失败，最小实现后 2 个通过；D12 的 mutation 成功后 refresh 失败场景也先红后绿。
- 第二阶段最终后端全量回归：连接 Docker PostgreSQL 后 174 个通过、0 个跳过、1 个 warning；warning 为现有 Starlette TestClient/httpx 弃用提示。
- 最终 Python 编译检查：`python -m compileall app eval` 通过。
- 最终离线评估：50 个用例全部通过，平均 recall 100%。
- 第二阶段最终前端回归：25 个测试通过，生产构建成功。

## S6 本轮审查缺陷修复

实现状态：已完成并通过定向回归与浏览器回归。

1. PostgreSQL 租户存在性检查与普通连接复用同一个 `contract_agent_runtime` 角色探测和生产 fail-closed 策略。非生产缺少角色时按既有降级策略设置租户上下文，不再无条件 `SET ROLE` 崩溃。
2. 死信保留期清理在 PostgreSQL 中使用删除与审计同事务接口；审计追加失败时删除回滚。JSON/InMemory store 保留本地开发 fallback。
3. 晋级和回滚写入规则版本使用带内容校验的幂等插入：相同版本 ID 且内容一致可重放，内容冲突返回状态冲突，不得静默覆盖。
4. 同条款规则发现与 LLM 发现只在标题主题集合一致时聚合，detail 中偶然提及多个主题不能再触发粗粒度去重。
5. 旧 API key 比较统一使用 UTF-8 SHA-256 摘要，非 ASCII 输入返回 401；重试退避的最终 jitter 结果再次受 `max_seconds` 封顶。
6. 退出登录清理任务状态并停止轮询；规则测试请求具备 busy、错误提示和失败结果清理状态。
7. 终态迭代删除通过租户约束的 `SECURITY DEFINER` 函数清理 canary 关联记录；runtime 角色只获得函数执行权，不获得 `deployments` 或 `shadow_observations` 的表级 DELETE 权限。

回归证据：后端定向测试 `126 passed, 2 skipped`；前端 Vitest `74 passed`；前端生产构建成功；Playwright 导航与交互测试 `16 passed`。随后连接隔离 PostgreSQL 测试库执行 Python 全量回归 `609 passed`，并完成 Docker backend、worker、frontend 重建及 `/health/ready` 检查。

## 已知架构限制

- PostgreSQL 模式已使用 Alembic、连接池、评估持久化和规则 runtime revision；持续集成环境仍需显式提供隔离的 TEST_DATABASE_URL。
- JSON store 适合单进程本地演示，不承诺跨进程原子性；生产多 worker 必须使用 PostgreSQL。
- 上传任务载荷仍依赖 `REPORT_STORE_DIR/job_payloads` 文件系统，不是对象存储；跨主机 worker 需要共享持久化目录。
- 尚无全局 LLM 速率限制、TTL 缓存或 single-flight 合并。
- 文档解析尚无 OCR，DOCX 也尚未按原始块顺序统一遍历段落与表格。

## S7 生产边界与长期运行加固

- PostgreSQL 部署的登录失败预算必须存储在全局 `login_rate_limits` 表中，并通过行锁保证跨实例累加原子性；达到阈值后所有 API 副本必须观察到同一阻断状态，成功认证后清除该键预算。

状态：已完成。

新增不变量：

1. 登录失败必须同时受应用进程和入口网关限流；未知用户仍执行等成本密码校验，限流键不得保存明文用户名。
2. 根 Store 在进程内只能初始化一次；应用启动应在接收请求前完成数据库连接和 schema 校验。
3. 同一租户、同一迭代只能存在一个活动 Canary；并发冲突必须映射为业务 409，不能暴露数据库 500。
4. 规则候选只有显式 CAS 转换可以改变状态；重复 create 不能把 accepted/rejected 回退为 open。
5. 删除报告时必须返回并补偿清理关联任务载荷；文件清理失败不得回滚已经提交的数据库事务。
6. TXT 解码必须识别 UTF BOM，并拒绝任何 NUL、非空白 C0/C1 控制字符或 Unicode 替换字符。
7. 前端持久化的审查视角必须经过白名单归一化；非法旧值回退 neutral。
8. 真实样本、候选和规则版本列表必须支持有界分页或轻量投影，避免无界读取 JSONB。

验收方式：先增加失败测试，再实施最小修复；完成后执行后端单元测试、隔离 PostgreSQL 全量测试、前端 Vitest、TypeScript 构建和 Playwright 回归。

实现结果：登录失败采用有界进程内失败桶并叠加 Nginx IP 限流；根 Store 在 lifespan 中加锁初始化；
Canary 唯一冲突映射为领域 409；候选 create 改为 insert-or-read；报告删除事务返回载荷路径并在提交后补偿清理；
文本解析支持 UTF-16 BOM 和控制字符质量门禁；三个治理列表使用有界分页；认证元数据和会话密钥使用显式缓存；
Nginx 增加基础安全头；`20260717_0011` 在数据库函数内部增加终态检查。

回归证据：无 PostgreSQL 环境后端全量 `564 passed, 69 skipped`；隔离 PostgreSQL 全量 `633 passed`；
前端 Vitest `86 passed`；TypeScript 与 Vite 生产构建通过；Playwright `16 passed, 2 skipped`；Docker backend、worker、frontend 健康，
`/health/ready` 返回 ok，Alembic head 为 `20260817_0016`。

## 2026-07-15 可靠性增量

实现状态：已完成。

新增不变量：

1. PostgreSQL 中报告创建、异步任务完成、反馈转真实样本、候选创建和候选驳回必须与审计事件共用一个事务；审计失败时业务写入回滚。
2. 所有结构切分策略最终生成的单个 `Clause` 不得超过 1500 字；无标点单句同样执行硬切分，字符偏移仍须映射到原文。
3. `/health/ready` 检查认证凭证租户与 `WORKER_TENANT_IDS` 的并集。
4. 归档和控制平面列表参数必须有上下界；报告归档通过 `(created_at, report_id)` 不透明游标分页，前端显式加载更多。
5. 前端规则板块只有加载成功后才能写入已加载集合；失败后再次进入必须重试，并发进入复用同一个 Promise。
6. 第三方 PDF/DOCX 解析异常统一包装为 `ContractParseError`，同步接口返回 HTTP 400，异步任务视为不可重试输入。
7. `JsonReportStore` 仅限开发和测试；生产配置缺少 `DATABASE_URL` 时拒绝启动。

真实样本中的 partial-label unexpected hit 只进入人工待裁决队列，不计入误报，也不得自动写入标签。执行 `python -m eval.run_eval --output data/outputs/review-queue-eval.json` 可生成结构化清单；人工复核后才能将规则写入 `expected_rule_ids` 或 `must_not_hit`。

## 最终交付验证结果

```powershell
$env:TEST_DATABASE_URL="postgresql://contract_agent:contract_agent@127.0.0.1:55432/contract_agent_test"
python -m pytest -q
python -m compileall app eval
npm.cmd run test --prefix frontend -- --run
npm.cmd run build --prefix frontend
python -m eval.run_eval
git diff --check
```

上述命令均已执行通过；PostgreSQL 报告存取、状态更新和过期任务租约语义均已连接真实 Docker PostgreSQL 验证。

## S8 多租户候选、自治循环与稳定分页

实现状态：已完成。

新增不变量：

1. 规则候选标识属于租户命名空间；数据库主键和幂等冲突目标必须同时包含 `tenant_id` 与 `candidate_id`。
2. 自治循环只复用 open 候选；accepted/rejected 候选不得重新进入评估。同一候选存在多次运行时必须选择最新运行。
3. 应用登录限流只能在直连来源属于 `TRUSTED_PROXY_NETWORKS` 时读取 `X-Forwarded-For`，并从右向左剥离可信代理，客户端伪造的左侧地址不得影响限流键。
4. 规则版本、真实样本和规则候选必须使用 `(created_at, id)` 键集游标分页，响应统一为 `items / next_cursor / has_more`。
5. 前端每个治理列表拥有独立的游标、加载锁和请求代次；重复“加载更多”不得追加重复项，晚到的旧刷新不得覆盖新数据。

实现结果：Alembic `20260720_0012` 将 `rule_candidates` 主键改为 `(tenant_id, candidate_id)`，后续 `20260817_0016` 增加会话撤销；自治循环过滤终态候选并保留 newest-first 查询的第一条运行；三个治理列表完成后端键集查询与前端稳定 ID 去重；解析器拒绝任何二进制控制字符。

回归证据：隔离 PostgreSQL 全量 `633 passed`；前端 Vitest `86 passed`；TypeScript/Vite 生产构建通过；CI Ruff 规则通过；`git diff --check` 通过。

## S9 可观测性、恢复与供应链闭环

实现状态：已完成代码与公开质量门禁；私有完整标签 holdout 仍由发布环境提供。

新增不变量：

1. `/metrics` 不得使用开发匿名身份；调用者必须具有 `metrics:read` scope，前端代理不得转发该路径。
2. Worker Metrics 只监听 Compose 私网端口，不映射宿主；每轮刷新 queued/running/dead-letter 深度，并记录任务耗时与重试。
3. PostgreSQL 指标区分事务上下文耗时和连接池 active/idle/timeout，不能把事务耗时命名为单条 query 耗时。
4. 恢复演练必须验证备份 SHA-256 和 Alembic schema revision；任一不一致都不得输出成功。
5. runtime、开发/CI 和性能依赖必须分别使用带 SHA-256 hashes 的锁文件；Docker 和 CI 使用 `--require-hashes`，pip 版本固定。
6. release/production 继续要求私有 complete holdout 并 fail closed；公开 synthetic、partial 和 unlabeled smoke 不得替代人工完整标注。

TDD 证据：Metrics 安全测试先复现匿名 200 和 Nginx 未隔离，修复后 3 项通过；恢复测试先因缺少 revision 比较失败，修复后供应链 6 项通过；运行时指标测试初始 6 项失败，接线后全部通过。最终隔离 PostgreSQL 全量 `681 passed`，前端 Vitest `91 passed`，Playwright `17 passed`，离线评估 `70/70`、smoke `250/250`，backend/worker/frontend 镜像构建及 Compose 健康检查通过。

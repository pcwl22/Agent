# P2 单模型基线：实现与运行记录

更新日期：2026-10-04。最新状态：网站1低速完成5份合同85/85例，网站5完成30/85后首次429触发停止；完整30份基线仍待验收。核验模块含新工具共113项测试通过。见 [低速恢复记录](verification_p2_recovery_2026-10-04.md)及 [首轮实验与修复](verification_p2_experiment_2026-10-04.md)。

## 实现

- app/verification/prompt.py：完整合同基线 Prompt，当前版本 contract-nli-fulltext-v2。检查定义、角色、否定、例外及交叉引用；候选片段同时提供 ID、偏移和原文摘录，避免要求模型数长文本字符。完整合同不截断。
- app/verification/provider.py：独立的兼容 chat/completions 接口，读取 .env 或进程环境配置，使用 JSON 输出模式；凭证不进入 manifest 或日志，禁止跟随携带认证的重定向。
- app/verification/baseline.py：只读取 inputs.jsonl；处理并发、调用次数、预估 token 预算、上下文预检和截止时间，逐例写入预测及事件。未知或失败输出不冒充 NotMentioned。
- eval/contract_nli/analyze_run.py：运行结束后独立读取 gold；校验来源及运行文件哈希、对齐所选案例，输出评分、使用量、延迟及错误清单。

新离线链路使用轻量 transport 和独立配置，没有把旧 app/llm/client.py 的 LangChain、全局 settings、租户策略等依赖带入核心。这是对原计划中“复用旧客户端”的调整：旧在线客户端继续使用，新基线保留可注入 provider 接口，便于后续统一适配。

## 运行约束

每个命题独立调用模型。temperature=0、非流式、JSON object 输出；默认最大输出 1,200 token。模型只返回判断、证据 ID 与简短依据，不保存 reasoning_content。

传输错误可有限重试，默认最多两次；模型结构错误不做自动 Prompt 修补。认证、余额、端点及静态请求错误会阻止后续排队任务继续调用，已在途请求可能仍返回。

2026-10-04修复后：CLI默认请求间隔2秒；单次运行内新请求与重试共享冷却，HTTP429至少冷却30秒并遵守更长的Retry-After；累计两次429后停止后续调用。参数为--min-request-interval、--rate-limit-cooldown、--max-rate-limit-events。程序化RunConfig默认间隔仍为0，调用方需显式设置。该保护不是跨进程账号配额管理，也不能保证满足未知TPM/日额度。

上下文预检使用“序列化消息 UTF-8 字节数 + 512”作为保守输入估计，加输出上限后与 context_token_limit 比较。它不是服务商精确 tokenizer；服务端实际拒绝超长输入仍记录为 CONTEXT_REJECTED。绝不切掉合同正文。

max_reserved_tokens 累计每次尝试的保守预留量，不是精确账单 token。真实 usage 单独汇总，未知值不记零。未取得匹配模型与时间的价格快照时，费用为 null。

max_seconds 控制新调用和重试的发起；请求使用 socket 超时。该截止不是强制终止所有在途连接的硬实时保证。预算耗尽时，剩余案例也写出 failed 记录。

运行目录不可覆盖；完成记录逐条 flush。中断后 manifest 保持 running，分析入口拒绝将不完整运行当作已完成实验。当前不自动续跑中断任务，重跑应使用新目录并记录重复请求成本。CLI 没有任何 completed 决策时退出码为 2。

## 运行产物

- manifest.json：公共服务配置、Prompt 版本及哈希、预算、输入哈希、文档 ID、解释器与依赖版本、时间和状态。
- inputs.jsonl：本次所选输入，不含答案。
- predictions.jsonl：每个案例的结构化结果。
- events.jsonl：每次尝试的返回模型标识、响应 ID、原始 JSON 内容、usage、耗时和错误码；不保存密钥或服务端错误正文。
- code/：核验核心与锁文件精确快照；另记录 Git HEAD 与已跟踪工作区 diff 哈希。未提交的新核心文件由快照覆盖。

独立分析生成 score.json、summary.json、errors.json。label_error、evidence_missing、evidence_extra 是可核对现象，语义原因需要真实结果和人工分析。全部调用失败时 model_quality_evaluation_available=false；评分器仍保留全样本 FN，但这些零分反映执行失败，不能用于比较模型能力。

## 复现命令

在 E:\Agent 下用 PowerShell 7 执行。独立环境已安装更新后的哈希锁定依赖 python-dotenv。

```powershell
& ./.venv/Scripts/python.exe -m pip install --require-hashes -r requirements-verification.lock.txt
& ./.venv/Scripts/python.exe scripts/check_verification_environment.py
```

直接在本地 .env 更新配置，不发送密钥到聊天或 Git。沿用 DeepSeek 时设置 DEEPSEEK_API_KEY；更换兼容服务时同时设置 LLM_API_KEY、LLM_BASE_URL、LLM_MODEL。进程环境变量优先于 .env。

已配置的网站可直接使用--site N --model 模型ID，读取网站N_API_URL / 网站N_API_KEY，不修改.env且不回退到其他网站密钥。网站根URL自动补/v1。当前配额未知，优先使用 [真实实验记录中的低速恢复命令](verification_p2_experiment_2026-10-04.md)，不要直接照下面的历史批量命令再次高并发运行。

先运行一个文档的 17 个命题（p2-canary-v1 已存在，使用新目录）：

```powershell
& ./.venv/Scripts/python.exe -m app.verification.baseline --inputs data/external/contract_nli/prepared-v1/dev_smoke/inputs.jsonl --output artifacts/verification/p2-canary-v2 --documents 1 --concurrency 2 --max-calls 34 --max-seconds 600
& ./.venv/Scripts/python.exe -m eval.contract_nli.analyze_run --dataset data/external/contract_nli/prepared-v1/dev_smoke --run artifacts/verification/p2-canary-v2 --output artifacts/verification/p2-canary-v2-analysis
```

确认有效响应和输出契约后运行固定的 30 份开发合同、510 个命题：

```powershell
& ./.venv/Scripts/python.exe -m app.verification.baseline --inputs data/external/contract_nli/prepared-v1/dev_smoke/inputs.jsonl --output artifacts/verification/p2-dev30-v2 --concurrency 8 --max-calls 1020 --max-seconds 3600
& ./.venv/Scripts/python.exe -m eval.contract_nli.analyze_run --dataset data/external/contract_nli/prepared-v1/dev_smoke --run artifacts/verification/p2-dev30-v2 --output artifacts/verification/p2-dev30-v2-analysis
```

这属于开发评测。完整开发集可将 dev_smoke 改为 dev，为 1,037 个案例配置最多 2,074 次尝试等适当预算。调优后的开发集最优值不能作为未见测试集成绩。

## 2026-10-03失败试运行（历史记录）

沿用配置中的 api.deepseek.com 和 deepseek-chat。2026-10-03，p2-canary-v1 对一个公开开发合同的 17 个命题启动了两次并发请求，均返回 HTTP 401。后续调用停止，17 个案例均为失败，没有合法模型判断；usage 未提供，token 和费用未知。

该运行保存 contract-nli-fulltext-v1 原始代码快照。v2 改善了证据输入表示、增加完成状态和环境记录等工程行为；没有依据模型准确率调 Prompt，因为本次没有有效模型输出。运行目录不混用版本。

原始产物位于 artifacts/verification/p2-canary-v1。更新后的分析器重新分析到 p2-canary-v1-analysis-v2，明确区分执行失败和模型效果。没有继续对 30 份开发集发起失败调用。

新核验模块 68 项本地测试通过；与原有编排、RAG、执行完整性及评测测试合并后，115 项通过、4 项外部服务测试跳过。记录为 artifacts/verification/p2-tests.xml 和 p2-compatibility.xml。静态检查、compileall、pip check 通过。当时远端 CI 与真实成功调用尚未验证；2026-10-04已完成真实小样本，最新结果和95项测试见上方实验记录。

后续仍需：确认站点服务/配额恢复 → 低速小样本验证新保护 → 新运行ID完成固定开发子集 → 完整错误分析。网站配置前缀和请求头现已接入；当前阻碍是批量可用性。原始HTTP401及本轮429/403均保留为失败记录，不能用于证明模型能力。P2保持进行中。

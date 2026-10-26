# 直连单 Agent 动作链路验收

日期：2026-10-10。已完成独立命令入口及32项相关离线测试，当前缺少官方接口密钥，真实 API 调用为0，尚未获得直连验收结果。

前两批网关开发验证均无合法初稿，继续五组效果对照无法回答协作是否有用。新入口先验证一个更小的问题：模型能否提交工具动作、成功读取原文，并返回通过字段、精确引用和证据可见范围校验的最终决策。它使用项目原创的两句英文合成文本，输入中没有评测标签；通过只表示这一个短输入上的协议链路可用，不表示合同质量、长文本可靠性或多 Agent 收益。

## 配置

新增显式 `--initial-protocol source-staged-coordinates-v1`，在prepare时选择成对且原文一致的位置字段契约；必须用新目录，执行/审计从计划读取版本。Small独立短案已完成读取→合法判断，660项回归通过，原始参数和位置检查均保留。默认仍为bound-v5，下一项验收公开合同。见 [位置契约与实测](coordinate_citations_2026-10-10.md)。

新增显式 `--initial-protocol source-staged-v1`，在prepare时选择原文覆盖驱动的读取/判断阶段，执行与审计从冻结计划恢复选择，必须使用全新目录。629项测试通过，同站GLM5.3实测完成阶段切换后仍返回placeholder待复核，链路未通过。见 [阶段协议与边界](staged_actions_2026-10-10.md)。

后续已用公益网站2 GLM5.3进行独立对照，原/新提示两项仍未完成短链路；官方profile只是预备选项，公益渠道采用相同验收标准。新增显式 `--initial-protocol completion-guided-v1`，可在prepare时选择，默认仍为bound-v5；execute与audit读取计划中的协议。必须使用新目录，不能接续旧冻结计划。实测和615项全量回归见 [完成提示对照](completion_guidance_2026-10-10.md)。

私有配置：[.env.direct.actions](../.env.direct.actions)。公开模板：[.env.direct.actions.example](../.env.direct.actions.example)。只在本地填写官方 Mistral 密钥；已有网关密钥不能视为官方接口密钥。文件已加入 Git 忽略规则，原 `.env.direct` 和 `.env` 保留。

```dotenv
LLM_BASE_URL=https://api.mistral.ai/v1
LLM_MODEL=mistral-medium-latest
LLM_API_KEY=
```

官方文档将该模型列为支持函数调用的模型，仍须通过本项目实际 schema 和多轮消息验收，不能仅凭模型目录判断兼容：[Mistral 函数调用文档](https://docs.mistral.ai/studio/conversations/function-calling)、[Chat API](https://docs.mistral.ai/api/endpoint/chat)。配置读取不合并进程凭据、生产 `.env` 或网关 profile。

当前入口会在发送前阻止官方 DeepSeek profile。其官方文档要求强制指定函数时关闭思考模式，严格工具 schema 使用 Beta 基础地址，并限制可用 schema 类型和对象必填字段；现有原生适配未实现这些转换，不应在只填密钥后直接发送：[DeepSeek Chat API](https://api-docs.deepseek.com/api/create-chat-completion/)、[严格工具 schema](https://api-docs.deepseek.com/guides/tool_calls/)。这是当前适配器的限制，不表示 DeepSeek 不支持 Agent。

## 执行

先进行零请求检查：

```powershell
.venv/Scripts/python.exe -m scripts.probe_direct_action_chain check
```

配置缺项时退出码为2，不创建实验目录。字段齐全仍只表示可准备实验，`inference_verified=false`。可通过 `--env-file` 指定其他独立兼容 profile。

配置齐全后，选择全新的输出目录并分开冻结与执行：

```powershell
.venv/Scripts/python.exe -m scripts.probe_direct_action_chain prepare --output artifacts/verification/direct-action-chain-001
.venv/Scripts/python.exe -m scripts.probe_direct_action_chain execute --output artifacts/verification/direct-action-chain-001
.venv/Scripts/python.exe -m scripts.probe_direct_action_chain audit --output artifacts/verification/direct-action-chain-001 --audit-output artifacts/verification/direct-action-chain-001/recheck
```

准备阶段冻结任务、提示/schema 注册信息、源代码快照、模型与接口公开参数、运行和 Agent 预算；不复制密钥。执行前检查冻结文件、当前源代码和实际 profile 是否匹配。预算为单并发、最多6次模型请求、10秒间隔、60秒请求超时、1536输出 tokens、300秒运行上限及240秒 Agent 上限，原有字段/引用检查和本地工具允许列表保留。

SQLite 保存请求意图、响应及终态；传输绑定关联提示哈希、schema 和预算，另存原生函数参数及明确的完成状态映射。首次429或致命HTTP错误触发停止，服务错误沿用账本停止规则，不切换接口或降级格式。此小探测不提供网络恢复和重跑：已启动目录再次执行会在发送前拒绝；中断后未知在途保留，必须先对账。成功后扩大验证时另建独立计划。

执行结束自动离线审计；`chain_gate_passed=true` 必须同时满足合法完成决策、至少一次工具调用和实际读取原文。`finished` 只代表运行收尾，失败决策仍使门禁为false且执行命令退出2。审计重放工具、重建提示和最终决策、逐字核对原生参数与账本，并统计已知/未知 usage，不读取私有 profile、不发模型请求。审计完整的失败记录与审计通过的成功链路分别报告。

## 离线验证及当前状态

新增14项入口测试，与原生传输及隔离 profile 测试合计32项通过，Ruff通过。覆盖成功读取→引用决策、未读证据、额外字段、错误引文、非法工具、首次429、源代码/计划/profile变动、审计记录篡改、缺密钥不回退，以及中断保留未知在途且拒绝重发。测试替身模拟HTTP响应，未连接外部服务；测试中仅令预算的请求时间槽立即到期，真实等待时长尚未实测。本步没有修改 `app/verification` 核心实现，没有重跑上一轮585项全量核验。

只读检查记录在 `artifacts/verification/direct-action-chain-readiness-20261010.json`，预备命令同样因缺少密钥停止，未创建真实实验目录。下一项填写 `.env.direct.actions` 后执行短合成链路；通过后才能进入公开合同小批、同初稿角色对照和未观察开发数据验证。P4/P5收益门禁保持未通过。

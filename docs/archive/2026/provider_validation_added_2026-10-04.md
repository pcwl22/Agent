# 新增网站模型验证记录

日期：2026-10-04（北京时间）。网站3补充了密钥，新增网站4、5。沿用上一轮合成探测，原网站1、2没有重新调用；历史通过结果不等于持续可用保证。

三个站点目录合计 56 个模型 ID，测试 51 个文本模型组合，共 102 次推理请求，1 个通过短文本严格 JSON 和长文本精确证据定位。图像/语音模型不适用本次 chat 文本任务，明确跳过。

| 网站 | 主机 | 目录模型数 | 测试数 | 两项均通过 |
|---|---|---:|---:|---:|
| 3 | ioll.pp.ua | 42 | 41 | 0 |
| 4 | muyuan.do | 1 | 1 | 0 |
| 5 | cngov.cc.cd | 13 | 9 | 1 |

## 测试方法与限制

短文本要求精确返回随机 nonce、算术结果、整数证据 ID。长文本有650条记录、62,320个字符，要求从开头、中间、结尾提取验证码及其记录编号。必须返回无代码块的 JSON 对象、精确字段和值、finish_reason=stop。缺失结束状态只能表示完整性无法确认，不等于已证明截断。

每模型至多2次调用，短文本通过后执行长文本；其他可复测错误去掉 response_format 再试短文本。并发4、socket超时60秒、max_tokens=4096、temperature=0、stream=false，携带显式 Accept 和 User-Agent。无服务端错误正文、密钥和 reasoning_content 日志。使用各站独立凭证且不跟随重定向。

结果反映当前网关、参数和时点。未通过不代表永远不可用；超时可能是服务延迟，HTTP错误可能是权限、路由或请求兼容性。一次合成探测不足以判断合同准确率、最大上下文或稳定可靠性。网关模型ID和返回model均不能独立证明底层模型身份，含multi-agent的名称也不能证明内部编排。

## 完整结果

| 网站 | 模型 | 严格 JSON | 长文本证据定位 | 去掉 JSON 模式复测 | 可进入合同小样本 |
|---|---|---|---|---|---|
| 3 | `MiniMax-M3` | TIMEOUT | 未测试 | TIMEOUT | 否 |
| 3 | `deepseek-v4-flash` | HTTP_400 | 未测试 | HTTP_400 | 否 |
| 3 | `gemini-3.1-pro` | 通过（3.97s） | Markdown 代码块 | 未测试 | 否 |
| 3 | `gemini-3.5-flash` | 通过（34.12s） | Markdown 代码块 | 未测试 | 否 |
| 3 | `gemini-3.5-flash-thinking` | Markdown 代码块 | 未测试 | 通过（36.81s） | 否 |
| 3 | `gemini-3.6-flash` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `gemini-3.7-flash` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `glm-4.6` | 通过（5.33s） | TIMEOUT | 未测试 | 否 |
| 3 | `glm-4.6v` | 通过（2.45s） | TIMEOUT | 未测试 | 否 |
| 3 | `glm-4.7` | 通过（2.94s） | TIMEOUT | 未测试 | 否 |
| 3 | `glm-4.7-flash` | 通过（2.20s） | TIMEOUT | 未测试 | 否 |
| 3 | `glm-5` | 通过（2.06s） | TIMEOUT | 未测试 | 否 |
| 3 | `glm-5-turbo` | 通过（2.23s） | TIMEOUT | 未测试 | 否 |
| 3 | `glm-5.1` | 通过（2.02s） | TIMEOUT | 未测试 | 否 |
| 3 | `glm-5.2` | TIMEOUT | 未测试 | TIMEOUT | 否 |
| 3 | `glm-5v-turbo` | 通过（3.11s） | TIMEOUT | 未测试 | 否 |
| 3 | `gpt-oss-120b` | 通过（0.98s） | TIMEOUT | 未测试 | 否 |
| 3 | `gpt-oss-20b` | TIMEOUT | 未测试 | TIMEOUT | 否 |
| 3 | `grok-4.20-0309-non-reasoning` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-4.20-0309-reasoning` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-4.20-multi-agent-0309` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-4.20-multi-agent-high` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-4.20-multi-agent-low` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-4.20-multi-agent-medium` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-4.20-multi-agent-xhigh` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-4.3` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-4.3-high` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-4.3-low` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-4.3-medium` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-4.5` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-4.6` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-build-0.1` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `grok-composer-2.5-fast` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `hy3` | HTTP_400 | 未测试 | HTTP_400 | 否 |
| 3 | `kimi-k2-instruct` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `kimi-k2.6` | TIMEOUT | 未测试 | TIMEOUT | 否 |
| 3 | `kimi-k3` | TIMEOUT | 未测试 | TIMEOUT | 否 |
| 3 | `laguna-s-2.1` | HTTP_400 | 未测试 | HTTP_400 | 否 |
| 3 | `mimo-v2.5` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 3 | `step-3.7-flash` | TIMEOUT | 未测试 | TIMEOUT | 否 |
| 3 | `x-preview` | HTTP_400 | 未测试 | HTTP_400 | 否 |
| 4 | `glm-5.2` | HTTP_500 | 未测试 | HTTP_401 | 否 |
| 5 | `grok-4.20-fast` | INVALID_JSON | 未测试 | INVALID_JSON | 否 |
| 5 | `grok-4.20-multi-agent-xhigh` | INVALID_JSON | 未测试 | 通过（22.62s） | 否 |
| 5 | `grok-4.3-fast` | 通过（3.97s） | Markdown 代码块 | 未测试 | 否 |
| 5 | `grok-4.3-high` | 通过（4.55s） | 通过（7.72s） | 未测试 | 是 |
| 5 | `mimo-v2.5` | INVALID_JSON | 未测试 | INVALID_JSON | 否 |
| 5 | `mimo-v2.5-pro` | INVALID_JSON | 未测试 | INVALID_JSON | 否 |
| 5 | `mimo-v2.6-flash` | INVALID_JSON | 未测试 | INVALID_JSON | 否 |
| 5 | `mimo-v2.6-pro` | INVALID_JSON | 未测试 | INVALID_JSON | 否 |
| 5 | `mimo-v2.6-pro-ultraspeed` | INVALID_JSON | 未测试 | HTTP_502 | 否 |

网站5 `grok-4.20-fast` 将算术表达式 `19 + 23` 原样填入 JSON，导致语法无效；`grok-4.20-multi-agent-xhigh` 的 JSON 模式响应拼接了两个对象，普通模式短文本复测通过。它们的问题不能仅用去掉 Markdown 围栏解决，也未执行长文本验证。

## 可考虑格式适配的模型

以下模型长文本响应去掉单层 Markdown 代码围栏后，JSON 内容与预期答案完全一致。本项仅做离线诊断，没有修改原通过标准，也没有将其计入可直接接入的候选：

- 网站3：`gemini-3.1-pro`，原始耗时3.41秒。
- 网站3：`gemini-3.5-flash`，原始耗时28.94秒。
- 网站5：`grok-4.3-fast`，原始耗时5.11秒。

## 跳过的非文本模型

- 网站3：`grok-imagine-image`（EXPLICITLY_EXCLUDED）
- 网站5：`grok-imagine-image-lite`（EXPLICITLY_EXCLUDED）
- 网站5：`mimo-v2.5-tts`（EXPLICITLY_EXCLUDED）
- 网站5：`mimo-v2.5-tts-voiceclone`（EXPLICITLY_EXCLUDED）
- 网站5：`mimo-v2.5-tts-voicedesign`（EXPLICITLY_EXCLUDED）

## 产物与后续

- 目录：artifacts/verification/provider-models-added-20261004.json
- 原始记录：artifacts/verification/provider-probes-added-20261004/，含请求任务、期望答案、响应、usage、manifest 和脚本快照。
- 脚本：scripts/verify_provider_models.py，现默认支持目录内所有站点，可通过 --sites 和 --exclude-model 控制范围。
- 本地10项探测器测试与Ruff检查通过。

下一步仍是从候选中选取对照模型运行真实 ContractNLI 小样本，并检查标签和证据指标。此次未修改 .env 或生产模型配置，P2合同基线尚未完成。未知价格与未经独立校验的 usage 不能给出可信费用结论。

上一轮结果：[网站1、2的模型验证](provider_validation_2026-10-04.md)。

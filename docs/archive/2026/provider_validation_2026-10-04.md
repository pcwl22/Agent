# 模型接口与长文本验证记录

后续更新：网站3已补充密钥，网站4、5已新增并测试，见 [新增网站验证](provider_validation_added_2026-10-04.md)。下文保留首轮原始结果。

验证日期：2026-10-04（北京时间）。目标是筛选可以进入 P2 合同基线试运行的接口，不是合同准确率评测。网站模型 ID 及响应 model 均来自网关，不能证明实际底层模型身份。

共验证 23 个站点/模型组合；第一批 23 个，补充请求头后复测网站2的 17 个。两批合计 63 次请求，另有 1 次网站2最小请求诊断。通过短文本严格 JSON 和长文本精确证据定位的组合有 7 个。网站3缺少 网站3_API_KEY，没有发送推理请求。

测试使用合成文本，不含内部资料：短文本返回随机 nonce、算术结果与整数证据 ID；长文本含 650 条记录、62,320 个字符，要求提取开头、中间、结尾三个验证码及精确记录编号。输出必须是完整 JSON 对象、字段和值精确匹配且 finish_reason=stop。Markdown 包裹、错误 ID、缺失结束状态均不通过当前严格接入标准。JSON 模式请求被接受不等于服务端强制执行 schema。

每个批次内每模型最多两次调用；短文本通过才测试长文本，否则在非认证/配额/路径拒绝时去掉 response_format 复测。temperature=0，max_tokens=4096，stream=false，并发3，socket 超时60秒。超时不代表模型永久不可用；单次延迟不能用作稳定性能排名。62,320 字符不是62k token，也不是模型最大上下文实测。

网站2默认 urllib 请求头首轮全为403；补充 Accept: application/json 和 User-Agent: ContractEvidence-ModelDiscovery/1.0 后获得推理响应。未改变密钥。这里记录的是兼容性恢复现象，尚未单独隔离 Accept、User-Agent 或网关瞬时状态的因果影响。两批随机 nonce 不同，试验结构相同。

| 网站 | 请求模型 ID | 严格 JSON | 长文本 | 不请求 JSON 模式的复测 | 可进入 P2 试运行 |
|---|---|---|---|---|---|
| 1 | `glm-5.2-200k` | HTTP_503 | 未测试 | HTTP_503 | 否 |
| 1 | `glm-5.3-200k` | HTTP_503 | 未测试 | HTTP_503 | 否 |
| 1 | `grok-4.7` | 通过（29.38s） | 通过（19.64s） | 未测试 | 是 |
| 1 | `ministral-14b-latest` | 通过（1.39s） | 通过（3.03s） | 未测试 | 是 |
| 1 | `ministral-3b-latest` | 通过（1.51s） | ANSWER_MISMATCH | 未测试 | 否 |
| 1 | `ministral-8b-latest` | 通过（1.45s） | 通过（3.38s） | 未测试 | 是 |
| 2 | `claude-sonnet-5.5-chat` | TIMEOUT | 未测试 | 结束状态缺失（不能确认完整完成） | 否 |
| 2 | `deepseek-v4.1-flash` | TIMEOUT | 未测试 | TIMEOUT | 否 |
| 2 | `diffusiongemma-26b-a4b-it` | 返回 Markdown 代码块 | 未测试 | 返回 Markdown 代码块 | 否 |
| 2 | `gemma-4-31b-it` | 返回 Markdown 代码块 | 未测试 | TIMEOUT | 否 |
| 2 | `glm-5.3` | 返回 Markdown 代码块 | 未测试 | 返回 Markdown 代码块 | 否 |
| 2 | `glm-5.3-flash` | 返回 Markdown 代码块 | 未测试 | 返回 Markdown 代码块 | 否 |
| 2 | `gpt-oss-20b` | 通过（8.38s） | ANSWER_MISMATCH | 未测试 | 否 |
| 2 | `grok-4.20-multi-agent-0309` | 通过（26.53s） | 通过（49.80s） | 未测试 | 是 |
| 2 | `grok-4.3` | 通过（20.41s） | 通过（26.36s） | 未测试 | 是 |
| 2 | `grok-4.5` | TIMEOUT | 未测试 | TIMEOUT | 否 |
| 2 | `grok-4.6` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 2 | `grok-4.7` | HTTP_426 | 未测试 | HTTP_426 | 否 |
| 2 | `kimi-k3` | 通过（51.14s） | TIMEOUT | 未测试 | 否 |
| 2 | `mimo-v2.5` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 2 | `mimo-v2.6-flash` | HTTP_500 | 未测试 | HTTP_500 | 否 |
| 2 | `nemotron-3-nano-omni-30b-a3b-reasoning` | 通过（50.31s） | 通过（21.91s） | 未测试 | 是 |
| 2 | `space-bunny` | 通过（3.22s） | 通过（5.70s） | 未测试 | 是 |

## 解释与下一步

网站1 ministral-3b-latest 将前两处证据编号 3、325 写成303、335；网站2 gpt-oss-20b 将第一处编号3写成33。两者可生成响应，但本次精确证据定位未通过。不能把接口可调用当作证据可靠。

候选模型仍需在固定 ContractNLI 开发样本上验证标签准确率、证据召回与精确率、失败率及耗时，才能决定基线和多 agent 分工。P2 尚未完成；本次不改生产模型、不改 .env、不修改合同 benchmark 的评分口径。

本次只验证非流式 chat/completions 与 JSON object 输出，没有验证工具调用、严格 JSON Schema、流式响应或最大上下文。缺少实际价格快照，费用未知；服务端 usage 不等于独立核实的账单。网站2 grok-4.20-multi-agent-0309 对长文本报告135,493个输入 token，明显高于其他通过模型的约14,600–18,300，计量口径未知，不能把该数值视为原文分词长度或直接跨模型比较成本。其网关名称含 multi-agent，也不能据此确认内部架构；在供应商说明清楚前不宜作为严格单模型对照。

## 复现与产物

脚本：scripts/verify_provider_models.py。它读取各站独立配置，禁止认证重定向，拒绝覆盖输出目录，记录请求配置、合成输入、预期答案、原始文本响应、usage 与错误码；不保存密钥和服务端错误正文。9 项本地测试通过，Ruff 通过。

```powershell
& ./.venv/Scripts/python.exe scripts/verify_provider_models.py --catalog artifacts/verification/provider-models-20261004.json --output artifacts/verification/provider-probes-new --timeout 60 --concurrency 3
```

原始批次目录：

- artifacts/verification/provider-probes-20261004
- artifacts/verification/provider-probes-headers-20261004
- 网站2最小请求诊断：第一批目录内 site2-diagnostic.json

原始实验产物目录被 Git 忽略；本报告和探测脚本可提交。每次结果是当时配置与可用性的快照。

# 工具动作传输适配与真实验收

日期：2026-10-10。范围：独立的合同命题核验开发线，未接入在线审查，也未升级默认控制器。

后续接入准备：已增加独立短合成链路验收命令，32项相关离线测试通过。原生路线采用新的 `.env.direct.actions` 官方Mistral模板；原DeepSeek配置保留，但需要专门适配后才能用于当前强制函数方案。当前仍缺密钥，真实直连请求0。见 [直连验收入口及配置](direct_action_chain_gate_2026-10-10.md)。

已实现两种显式启用的传输适配，并通过585项核验回归。但 `muyuan.do/mistral-medium-latest` 的两批六例开发验收均没有有效初稿，当前渠道仍不能支撑多 Agent 效果对照。

## 实现与边界

`app/verification/structured_actions.py` 根据项目拥有的 system 提示精确哈希选择初稿、核查或裁决 schema，将原有 Pydantic schema 作为 `response_format=json_schema` 发送。消息内容不变，未知提示在发送前拒绝，不降级为普通 JSON。

`app/verification/native_actions.py` 使用同一套 schema，强制提交唯一的 `submit_contract_action` 函数。仅接受一个同名函数调用、字符串参数、空文本及 `finish_reason=tool_calls`；参数原样进入本地动作解析器。传输层明确将这一种完成状态映射为本地 `stop`，原生状态及参数另存审计记录。它提交的是控制器动作，本地允许列表才决定是否执行文档工具。

两种方式都保留动作类型、禁止额外字段、已读取证据范围、精确原文和工具允许列表检查；不会去除代码围栏、删除错误字段、猜测调用或修补旧响应。普通 `ChatProvider` 仍默认使用原有 JSON 模式。新增 schema 计入单次保守字节预检，这不是 tokenizer，也不替代运行器累计预算。

请求 schema 和强制函数选择的实现参考 [Mistral structured output 文档](https://docs.mistral.ai/studio/conversations/structured-output/custom)、[Chat API 参数](https://docs.mistral.ai/api/endpoint/chat) 和 [function calling 文档](https://docs.mistral.ai/studio/conversations/function-calling)。第三方渠道实际返回值由本地严格验收；请求携带 `strict=true` 并不证明上游执行了该约束，也不证明实际模型身份。

## 两批真实结果

沿用合同13的 nda-1/10/11/12/13/15，均是已经观察过的开发案例。每批独立冻结计划、源代码和输入，各自重新生成初稿，四个复核分支在本批内共享初稿。只改变传输选项，提示、工具、案例、校验和预算不变：并发1、间隔10秒、请求60秒、输出4096 tokens、每组最多60次调用/1200秒；保留跨分支服务停止及未知在途保护，不重试或切换模型。

| 传输 | 实际请求 | 有效初稿 | 复核模型请求 | 已知 / 未知 usage 请求 |
| --- | ---: | ---: | ---: | ---: |
| JSON Schema | 13 | 0/6 | 0 | 12 / 1 |
| 原生单函数 | 14 | 0/6 | 0 | 9 / 5 |

JSON Schema 批次仍有非 JSON 动作、空文本未完成输出及一次连接错误。不能据此确定约束在哪一层失效。

原生批次9次响应满足传输形状并原样提取参数，其中8次工具动作通过本地校验；唯一的最终决策仍在引用中多带 `start/end`，因此拒绝。其余5次请求为2次 HTTP 500、3次原生调用形状拒绝。拒绝记录没有保存完整上游正文，不能从中进一步声称是错函数名或多函数调用。六例初稿最终失败原因分别为动作错误、HTTP 500、原生形状拒绝、HTTP 500、原生形状拒绝、原生形状拒绝。

两批合计27次请求，21次 usage 已知、6次未知；已知输入214,904、输出1,799 tokens。未知消耗及金额不按零计算。当前两批未知在途均为0；此前本地中断批次的一项未知标记继续保留，不重发。

五组各自保存六个失败终态，原始 `paired_comparison_complete=true` 只代表记录完整。没有有效初稿，复核和裁决实际调用均为0，公开摘要明确 `role_effect_evaluation_available=false`。不能把零分解释为角色等效、调用节省或协作收益，也不能据这一个开发合同推断总体模型质量。

## 验证与审计

新增17项 schema 测试、14项原生函数测试，覆盖默认行为、提示绑定、输入复制、发送前预算、失败不降级、函数形状拒绝、密钥回显阻止落盘，以及无法绕过字段、证据可见范围和工具允许列表的检查。最后全量核验585项通过；相关生产模块及测试 Ruff 检查通过。这不表示整个现有业务系统的测试均已执行。

两批请求均通过独立持久化轨迹审计，分别与离线重算一致；另有13条 schema 传输绑定审计、14条原生传输绑定审计。原生9条参数逐字匹配账本内容，明确记录状态映射。离线审计没有模型调用，415份此前归档产物哈希保持不变。冻结后不修改旧计划或源代码快照。

公开摘要：[JSON Schema 结果](../../../eval/contract_nli/results/structured_actions_schema_20261010.json)、[原生函数结果](../../../eval/contract_nli/results/native_actions_function_20261010.json)。完整开发产物分别在 `artifacts/verification/structured-controller-medium-20261010/` 与 `artifacts/verification/native-controller-medium-20261010/`，包含账本、两次分析、传输审计、形状诊断与最终检查；私有 profile 不进入公开结果。

## 下一项

P4/P5收益门禁仍未通过。下一项先用明确支持强制函数调用的稳定直连配置验收“工具动作→读取证据→合法最终决策”完整链路。已有隔离 `.env.direct` 路线继续使用；若接口配置尚未齐备，先完成离线接入检查，不将密钥发到聊天中。通过动作协议门禁后，再做同初稿、同预算的角色对照，并扩大到未观察的合同。当前两种适配保留为显式实验入口，不提升为默认路径。

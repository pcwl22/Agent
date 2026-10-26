# 模型验证范围

用户补充请求额度：x666.me每5分钟65次，elysiver.h-e.top每10分钟300次。当前实验维持并发1、推理请求间隔至少10秒，不根据新额度临时提高并发或修改已冻结预算。额度记录见 [站点限制](verification_provider_limits_2026-10-12.json)。

2026-10-12用户指定：后续真实接口测试只使用DeepSeek、Qwen、GLM、Grok、Gemini五个系列。下一批简单全文JSON基线改从该范围选择模型，此前Small的后续计划不再执行。已有其他模型的账本、失败结果和报告保留，不重跑或改写。

`scripts/verification_model_scope.py`提供请求别名白名单，大小写不敏感，支持供应商命名空间；只识别明确系列前缀，不从space-bunny等未知别名或任意字符串中的片段推测模型家族。这是请求别名分类，不认证网关实际使用的上游模型。

短链路CLI `scripts/probe_direct_action_chain.py`和公开合同CLI `scripts/run_coordinate_contract_pilot.py`在prepare/execute阶段检查白名单。不符合范围返回MODEL_FAMILY_NOT_ALLOWED、api_calls=0，不准备或发送实验，不自动换模型。准备计划记录candidate_scope，并快照策略代码；离线audit仍可核对旧模型的记录，不发推理请求。新runner应复用同一发送前检查；此前临时模型筛选脚本仅作为历史代码保存，不用于继续筛选范围外模型。离线假Provider/fixture不是真实接口测试。

本次只筛选2026-10-10保存的目录，未刷新接口、未发送推理。得到以下历史站点与model ID组合数量，包含重复站点别名以及可能不适用于文本任务的ID，不是当前可调用的模型数量：

| 系列 | 历史组合数 |
| --- | ---: |
| DeepSeek | 3 |
| Qwen | 4 |
| GLM | 17 |
| Grok | 28 |
| Gemini | 5 |

离线候选清单位于 `artifacts/verification/model-scope-20261012/saved-catalog-candidates.json`，保存目录来源与哈希。下一次推理前先核对当前目录，选定有限的精确ID与顺序，保留超时、限流停止、未知在途不重发、全队列分母及原文引用检查。

28项相关离线回归通过，覆盖允许/拒绝系列、模糊别名、两个CLI的发送前拦截、冻结策略与代码、原配置缺失、既有DeepSeek原生适配限制以及旧批离线审计。旧Mistral私有profile的真实准备命令也返回白名单拒绝，输出目录未创建。2,287份历史产物哈希保持不变，本次目录请求与推理请求均为0。

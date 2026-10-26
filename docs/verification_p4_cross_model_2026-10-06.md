# P4：冻结v5的跨模型对照

## 本轮目的与边界

上一轮6例中，两版初稿和四个复核分支都只正确4/6，两个NotMentioned被误判为Contradiction。本轮冻结v5，用同一站点上的两个模型别名比较，区分模型适配问题与增加Agent调用的收益。没有增加v6提示、改变引用校验、放宽格式标准或重标已有案例。

使用原有`synthetic-binding-v1`全部6例，两个命题组、每类2例；它们已经观察过，属于开发诊断集，不是新增保留集或真实合同。单作者合成标注及证据集合不确定性继续保留。选择另一模型依据目录及通用接口探测，不根据这些任务的gold挑选模型。

## 模型选择与兼容性验证

历史可用的同站别名`grok-4.7`先被复测，当前短探测返回`sum="19+23"`，未满足整数42的既定标准，耗时59.52秒，finish_reason为stop。没有执行长文本探测，也没有纳入正式对照；这只表示本次探测未通过，不证明模型永久不可用或普遍缺乏推理能力。

网站1的当前目录包括`codestral-latest`、`grok-4.7`、三种Ministral别名、两种Qwen别名及两种Voxtral别名。选择同站新出现的`qwen3.8-27b-262k`作另一候选，使用与Grok完全相同的合成探测输入和严格标准：

| 别名 | 短JSON探测 | 长文本定位 | 是否进入本轮对照 |
|---|---|---|---|
| grok-4.7 | 数值/类型不符，59.52秒 | 未调用 | 否 |
| qwen3.8-27b-262k | 通过，15.42秒 | 通过，25.38秒 | 是 |

长文本仍是650条原创合成记录、约62k字符的三点精确定位，不是262k上下文能力测试。网关别名及response model不能独立证明底层模型身份、参数量、最大上下文或架构，报告不将名字中的数字当作已验证规格。网站5继续停止，没有通过更换站点规避限流。

本轮探测有3次推理调用，另有2次模型目录GET。第一次GET因本地路径拼接错误请求`/v1/chat/models`而收到404；修正到历史使用的`/v1/models`后成功。旧记录、旧脚本和诊断保留在单独目录；该404不计为模型能力或推理接口失败。没有放宽Grok的判定，也没有修改`.env`。

探测记录：

- `artifacts/verification/p4-cross-model-preflight-20261006/`：目录路径错误及诊断。
- `artifacts/verification/p4-cross-model-preflight-20261006-v2/`：当前目录、Grok原始响应。
- `artifacts/verification/p4-cross-model-preflight-qwen27b-20261006/`：Qwen短/长探测及usage。

## 运行器与验证

新增`app/verification/cross_model_runner.py`。所有模型必须使用同一端点、不同别名；统一冻结输入、v5初稿/自查/新角色profile、配置、源码、顺序。每个模型先生成自己的初稿，其内部两分支共享逐例相同初稿。模型之间不共享初稿，不能把更换模型后的初稿改善记为协作改善。

目录使用稳定的`model-1/model-2`编号，模型名只作为数据保存。禁止重复模型、不同端点和包含非公开字段的配置，在调用前拒绝。任一模型触发provider abort（包括首次429），停止后续分支及模型，不轮换端点。共享初稿在实际调用总量中只计算一次。

新增`eval/contract_nli/analyze_models.py`，检查跨模型配置、顺序、停止状态、冻结源码、嵌套实验及调用计数，再重放原有v5评测。新增9项测试涵盖正常对照、429跨模型停止、配置拒绝、profile漂移、重复计费及停止状态篡改。359项本地核验测试通过，Ruff通过，记录为`artifacts/verification/p4-cross-model-tests-20261006.xml`。

v5三个角色profile与上一轮逐字段相同；本轮仅新增编排与评测模块，没有修改原v5推理协议。固定运行顺序为Ministral → Qwen，每个模型内部initial → self → reviewer，无随机顺序、重复抽样或显著性结论。

## 冻结的实验条件

- 站点1，依次请求`ministral-14b-latest`、`qwen3.8-27b-262k`；旧模型也在本轮重新运行，不只引用历史结果。
- 输入SHA-256：`c2caebfc3f9ec9dff78d1f09013cae1f22623776dfbf109fb2034b8dbb8e9f43`。
- 每模型每组最多60次调用、900秒；初稿/核查/裁决的单例上限与上一轮一致。
- 单并发、请求间隔至少6秒、超时60秒、输出最多4096token、首次429停止后续所有组。
- 所有未完成、失败及无判断保留在6例分母；不根据结果只重跑错例。
- usage是网关报告值，不作为不同模型分词效率或实际账单的独立证明。没有可信价格快照，费用为null。

运行目录：`artifacts/verification/p4-cross-model-v5-6-20261006/`。每层保存冻结协议、输入、逐次响应、工具账本及推理源码快照。

```powershell
& ./.venv/Scripts/python.exe -m app.verification.cross_model_runner --inputs artifacts/verification/synthetic-binding-v1-20261006/inputs.jsonl --output artifacts/verification/cross-model-new --site 1 --models ministral-14b-latest qwen3.8-27b-262k --cases 6
& ./.venv/Scripts/python.exe -m eval.contract_nli.analyze_models --dataset artifacts/verification/synthetic-binding-v1-20261006 --experiment artifacts/verification/cross-model-new --output artifacts/verification/cross-model-new-analysis
```

每次使用新目录。模型目录和可用性可能变化，运行前应按同一标准验证候选，不推定本次通过意味着永久可用。

## 结果

六组已完成，随后统一评分；运行中未修改推理协议、输入或预算。冻结协议SHA-256：`1424af45eac2111a111484786d6a2a6c65f4765b31fe347a285e88d1fc467e80`。

| 模型 | 组别 | 完成 | 标签正确 | 标签与证据集合同时正确 | macro-F1 | 本组新增调用 |
|---|---|---:|---:|---:|---:|---:|
| Ministral | 初稿 | 6/6 | 4/6 | 3/6 | 0.5556 | 12 |
| Ministral | 自查 | 6/6 | 4/6 | 3/6 | 0.5556 | 12 |
| Ministral | 独立审查 | 6/6 | 4/6 | 3/6 | 0.5556 | 12 |
| Qwen | 初稿 | 6/6 | 5/6 | 4/6 | 0.8222 | 12 |
| Qwen | 自查 | 4/6 | 4/6 | 4/6 | 0.7778 | 10 |
| Qwen | 独立审查 | 4/6 | 4/6 | 3/6 | 0.6667 | 10 |

正式对照共68次调用；加上兼容性探测3次，本轮推理共71次。两次目录GET单列，不算推理。正式对照68次usage全部已知，网关报告输入261,722、输出26,489 token，费用未知。分支成本包含复用初稿时，Ministral两分支各24次、Qwen两分支各22次；不能将这些归属数相加作为实际总调用。

Ministral仍把案例3、4的NotMentioned误判为Contradiction，两个审查分支均未纠正。Qwen初稿正确识别案例3，但案例4仍错误；两个Qwen审查分支均将案例4纠正为NotMentioned。这是一次额外审查纠错，且自查同样做到，不能归因为独立角色的特有收益。

Qwen自查在案例1、6失败，独立审查在案例2、6失败；均发生于assessment第一条输出，未进入裁决，各丢失2个原本标签正确的结果。4条原始响应都在`citations`项中多提交`start/end`，而v5只允许`span_id/quote`。原样重放确认`extra_forbidden`及引用项被拒绝后连带的`too_short`；不是传输错误，也没有自动删字段、放宽校验或补跑。正式对照provider错误0，动作协议错误4。

所有成功的案例1均只引用[4]，而冻结标注要求[3,4]，证据完整性问题仍在。精确引文能证明出处，不能替代证据集合完整性及语义正确性评估。

汇总、逐例结果与原始错误重放分别保存为：

- `eval/contract_nli/results/p4_cross_model_v5_6_20261006.json`
- `eval/contract_nli/results/p4_cross_model_v5_6_diagnostics_20261006.json`
- `eval/contract_nli/results/p4_cross_model_schema_failures_20261006.json`
- `artifacts/verification/p4-cross-model-v5-6-20261006-analysis/`：独立重放评分、评测源码及数据副本。

## 决策与下一步

不升级默认流程。Qwen初稿比Ministral多正确1例，但仅一次固定顺序、6例已观察合成集对照，不支持总体能力排名。Qwen自查和独立审查都纠正1例、因协议失败丢失2例，未得到多Agent净收益证据。

下一项先明确输入位置元数据与输出引用字段边界，作为独立v5.1提示版本；保持v5校验器、证据规则、初稿和裁决提示不变，做同初稿v5/v5.1对照。该批6例仍只作兼容性回归；完成后再冻结配置，扩大未观察完整开发合同，不靠修复旧例宣称泛化。

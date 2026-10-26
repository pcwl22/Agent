# P4：审查引用输出的字段边界

## 问题与修改

冻结v5跨模型实验中，Qwen的自查和独立审查各有2次assessment失败，原始响应都向`citations`写入额外`start/end`。这些字段存在于输入的原文定位信息中，但不属于输出引用Schema。原样重放记录见`eval/contract_nli/results/p4_cross_model_schema_failures_20261006.json`。

新增实验版本`v5.1`，只在assessment系统提示末尾明确每个引用恰有`span_id/quote`两个键，位置元数据不复制到答案；规则不限制工具请求中的位置参数，也不允许为规避格式要求改标签或删必要证据。

`citation_output_adjudication.py`直接复用v5的Schema、原文可见性、精确引文、候选与结果一致性校验。原v5模块保持不变，旧profile哈希回归校验。初稿仍为v5，裁决提示相同；没有输出清洗、自动去字段、非法动作重试或回退到初稿。默认入口不变，仅`--protocols v5.1`显式启用。

## 冻结验证设计

使用已观察的`synthetic-binding-v1`全部6例，在网站1同一`qwen3.8-27b-262k`别名上依次运行：v5初稿、v5自查、v5独立审查、v5.1自查、v5.1独立审查。四分支逐例共用同一初稿，只运行一轮，失败保留在分母，不选择补跑错例。

主检查是输出协议完成率，另报告三分类macro-F1、标签与证据同时正确数、初稿正确答案丢失数及全部调用。旧协议在本轮重跑，上一轮只作背景。该6例曾用于诊断本次改动，属于开发回归，不是独立保留集，不能据此宣称泛化或多Agent收益。

单并发、请求间隔6秒、超时60秒、最多4096输出token、每组60次调用/900秒；首次429停止后续所有组，不轮换网站。角色步数、调用及共享工具预算不变。实验开始后不再改推理代码、数据或配置，全部结束后统一评分。

```powershell
& ./.venv/Scripts/python.exe -m app.verification.adjudication_runner --inputs artifacts/verification/synthetic-binding-v1-20261006/inputs.jsonl --output artifacts/verification/p4-citation-output-v51-6-20261006 --site 1 --model qwen3.8-27b-262k --cases 6 --initial-protocol v5 --protocols v5 v5.1 --max-seconds 900
& ./.venv/Scripts/python.exe -m eval.contract_nli.analyze_adjudication --dataset artifacts/verification/synthetic-binding-v1-20261006 --experiment artifacts/verification/p4-citation-output-v51-6-20261006 --output artifacts/verification/p4-citation-output-v51-6-20261006-analysis
```

目录需全新；模型别名不是底层身份或规格的独立证明。usage按网关报告，缺价格依据时费用为null。网站5继续停止。

## 验证与结果

374项本地核验测试通过（上轮359项，本轮增加15项），Ruff通过。回归覆盖新旧版本的精确引用、非法ID、重复/空引用、候选标签一致性；另外验证v5.1仍拒绝额外位置字段、缺少原文视图不能通过独立重放，以及四分支共享相同初稿。测试记录：`artifacts/verification/p4-citation-output-tests-20261006.xml`。

冻结协议SHA-256：`df0e256adc3a28da46c708d6ed3a2b7c62a634950d7756c62f2adf24c471fae9`。五组全部按计划运行完毕，评测独立重放工具账本、原始动作、引用及候选选择后评分。

| 组别 | 完成 | 标签正确 | 标签与证据集合同时正确 | macro-F1 | 本组新增调用 |
|---|---:|---:|---:|---:|---:|
| v5初稿 | 6/6 | 5/6 | 4/6 | 0.8222 | 12 |
| v5自查 | 4/6 | 4/6 | 3/6 | 0.7778 | 10 |
| v5独立审查 | 4/6 | 4/6 | 4/6 | 0.7778 | 10 |
| v5.1自查 | 6/6 | 5/6 | 4/6 | 0.8222 | 12 |
| v5.1独立审查 | 6/6 | 6/6 | 5/6 | 1.0000 | 12 |

v5自查案例4、5，以及v5独立审查案例2，均因引用多余`start/end`失败，原样Schema重放已确认。v5独立审查案例1另有`INVALID_PROVIDER_RESPONSE`，usage未知，不能归为模型输出字段错误，不能将未知消耗记零。运行中按总失败数描述的“旧版独立审查两次协议失败”在最终审计中已更正为一次动作错误、一次网关响应异常。

v5.1两个分支无动作协议或provider错误，没有使用自动修复或重试。旧版自查丢失1个初稿正确标签；旧版独立审查纠正1例、丢失2个初稿正确标签。v5.1自查保留原初稿结果，仍把案例4的NotMentioned判为Contradiction；v5.1独立审查将它纠正为NotMentioned，同时保留全部5个原本正确标签。

独立审查对案例4识别到：测试期间、到期前的保留许可，没有直接规定到期后的许可或禁止。因此原来的C不成立，应为N。这是本次观察到的一个有效纠错；自查没有纠正。但此前同案例自查也曾纠正，且本轮没有重复采样，所以不能声称独立角色稳定优于自查。

v5.1两组案例1仍只引用[4]，遗漏冻结标注中的[3]，所以联合精确正确低于标签正确。未修改gold，也未用标签满分掩盖证据缺口。

实际共56次模型调用，55次usage已知、1次未知；已知部分网关报告输入214,490、输出25,364 token，不能当成全部消耗。没有429，费用仍为null。v5.1两条分支各新增12次，包含初稿的归属调用各24次，实际总量只计算一次初稿。相同调用上限不意味着相同token或费用：v5.1自查/独立审查新增输出分别4,948/9,384 token，执行时长分别95.02/127.11秒；这些时长不含共享初稿，不能当作端到端用户延迟。

交付记录：

- `eval/contract_nli/results/p4_citation_output_v51_6_20261006.json`：完整指标、转移及证据审计。
- `eval/contract_nli/results/p4_citation_output_v51_6_diagnostics_20261006.json`：逐例结果、失败类别及原样Schema重放。
- `artifacts/verification/p4-citation-output-v51-6-20261006/`：冻结配置、逐次响应、工具账本、源码。
- `artifacts/verification/p4-citation-output-v51-6-20261006-analysis/`：评测重放、源码及数据副本。

## 决策与下一步

在本批已观察回归案例中，字段边界提示消除了观察到的额外位置字段失败；这是兼容性改善证据，不是保证其他任务不再出错。独立审查多纠正1例，是值得继续验证的信号，还不足以升级默认流程或写进简历作为总体准确率提升。

下一项冻结v5.1，选取此前未运行过的完整开发合同（在读取gold或模型输出前锁定文档），保留初稿、自查、独立审查三组，以及所有失败与未判断分母。先验证长合同上的完成率、N/C边界、证据完整性和消耗，再按预先约定的重复次数确认收益；不继续围绕当前6例改提示，不触碰测试集。P4/P5整体验收仍未完成。

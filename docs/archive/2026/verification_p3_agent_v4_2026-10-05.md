# P3 单Agent V4：模型动作与执行终态分离

日期：2026-10-05。本轮针对V3真实试跑中的3次status/label混淆，简化最终输出协议。检索策略、分类语义、证据权限、预算和参数纠错范围均不改变。

## 协议

模型可以提交三种动作：

```json
{"kind":"tool","request":{"operation":"read_spans","span_ids":[0]}}
{"kind":"decision","label":"Entailment","evidence_span_ids":[0],"reason":"Brief grounded reason."}
{"kind":"review","reason":"Insufficient evidence."}
```

以上仅为结构示例，不是建议答案。decision必须包含label、evidence_span_ids和reason，review只允许kind和reason。模型不填写status；控制器将通过校验的decision构造成completed，将review构造成needs_review。存储和评分仍使用原有contract-verification-decision/v1，不改变下游评分口径。

旧kind=final、额外status、review携带label或引用、布尔span ID、未知ID、重复字段、损坏或被截断的JSON均不会被静默修正为成功。只有已知工具的参数错误可以走原有最多2次反馈，仍消耗相同步数与调用额度。错误结论不做语义重试。

构造终态后仍校验：Entailment/Contradiction必须有引用，NotMentioned必须无引用；提交判断前必须读取过原文，全部引用必须属于该输入且完整出现在已返回的原文范围内。控制器生成completed表示输出满足协议和证据访问约束，不表示语义一定正确；正确性由独立gold评分衡量。

最后一个允许的步骤/调用槽位只允许decision或review，继续请求工具会停止为FINAL_ACTION_REQUIRED。review可以在尚未获得足够原文时提交；预算终止仍可以产生控制器生成的needs_review。保留V3的工具限制说明与有界纠错，提示词及控制消息同步使用新动作名。

## 版本与验证

使用`--policy v4`显式选择。默认仍为V2；V2、V3与固定检索提示词哈希保持不变。固定检索控制组继续使用旧协议，避免更改历史对照定义。本轮213项核验测试通过（新增25项），Ruff通过；测试记录为`artifacts/verification/p3-agent-v4-tests.xml`。

```powershell
& ./.venv/Scripts/python.exe -m app.verification.agent_runner --inputs data/external/contract_nli/prepared-v1/dev_smoke/inputs.jsonl --output artifacts/verification/p3-agent-v4-new --site 1 --model ministral-14b-latest --mode agent --policy v4 --documents 1 --max-calls 170 --max-seconds 1800 --max-output-tokens 2048
```

实验协议在调用前保存于`artifacts/verification/p3-v4-dev1-protocol-20261005.json`，SHA-256为`0ab39ef5398091c5f2ec1acc57e79509f00f7407186878aa79ddce427ff7133e`。协议记录输入哈希、全部17个case ID、执行源码哈希及配置。V4提示词哈希为`980d3f7b93ca09a4bb5de72ff064327b88f22fe8f0da040873d4f9c7d281d35b`。

样本为输入顺序第一份开发合同的全部17个命题，与V3及旧V2的相同17例比较。每6秒最多发起一次请求，单并发，首次429停止，不使用网站5，不依据结果挑选重跑。原始运行保存于`artifacts/verification/p3-agent-v4-dev1-20261005/`。

这份合同已被开发过程观察。此实验用于检查协议和行为回归，不能证明独立留出集上的提升，不能据此声称多Agent收益或改变默认版本。网关底层模型身份未独立验证；token按网关返回值记录，不从未知单价估算费用。

## 真实结果

独立评分及证据审计已完成。失败、复核请求全部保留在17例分母中。

| 指标 | V2同合同子集 | V3 | V4 |
|---|---:|---:|---:|
| 标签正确 / 17 | 11 | 11 | 14 |
| 提交结论 / 17 | 15 | 13 | 15 |
| 失败 / 需复核 | 1 / 1 | 3 / 1 | 0 / 2 |
| macro-F1 | 0.4111 | 0.2933 | 0.5432 |
| 证据span F1 | 0.5098 | 0.5652 | 0.5882 |
| 标签+证据集合联合精确正确 / 17 | 2 | 3 | 2 |
| 模型调用 | 82 | 80 | 100 |
| 输入token | 488,523 | 501,697 | 662,767 |
| 输出token | 3,648 | 3,421 | 3,773 |
| 已提交上下文中的标准证据span / 24 | 16 | 18 | 17 |
| 工具结果未进入后续模型请求的次数 | 1 | 0 | 0 |

V4运行约596秒，100次调用均有usage记录，没有429、传输错误、非法动作或参数纠错反馈。5例进入final阶段，其中3例提交decision，2例提交review。此前V3因status混淆失败的`nda-2`在V4中标签正确，`nda-7`虽然格式合法但标签仍错；`nda-18`提交复核。因此不能把协议成功等同于业务成功，也不能把本次增加的3个正确标签全部归因于消除status字段。

两个review为`nda-18`和`nda-8`，gold均为NotMentioned，本次没有答对该类别。保留复核结果，不根据评测标签将其事后转成NotMentioned。与V3相比调用次数增加25%，输入token增加约32.1%；本轮没有成本下降结论。

证据仍是主要限制：24个标准span中有7个未检索到，2个已经提交却未引用，另有12个多余引用；无“返回但未提交”的标准证据。14个正确标签中只有2个同时满足标准证据集合完全一致。证据指标按官方span集合计算；多余引用表示与标准集合不一致，不自动等于语义无关，后续需分别检查。

示例：`nda-3`读到了标准span 18，最终只引用span 19；`nda-4`缺少未检索到的span 33及已读但未引用的span 13；`nda-7`漏掉标准span 43并给出错误标签。以上仅作开发错误诊断，不将具体gold ID写入推理提示或检索规则。

独立分析保存于`artifacts/verification/p3-agent-v4-dev1-20261005-comparison/`，含三个版本的完整运行检查、同17例评分和证据审计。分析脚本`artifacts/verification/p3-v4-compare-20261005.py`还验证预先保存的协议哈希、输入顺序、执行配置及三个版本的源码快照，完整校验后才筛选V2对应17例。可提交摘要为[p3_agent_v4_dev1_20261005.json](../../../eval/contract_nli/results/p3_agent_v4_dev1_20261005.json)。

新运行可分别使用以下命令评分和审计；输出目录必须不存在：

```powershell
& ./.venv/Scripts/python.exe -m eval.contract_nli.analyze_run --dataset data/external/contract_nli/prepared-v1/dev_smoke --run artifacts/verification/p3-agent-v4-new --output artifacts/verification/p3-agent-v4-new-score
& ./.venv/Scripts/python.exe -m eval.contract_nli.retrieval_audit --dataset data/external/contract_nli/prepared-v1/dev_smoke --run artifacts/verification/p3-agent-v4-new --output artifacts/verification/p3-agent-v4-new-evidence
```

## 决策与下一步

保留V4作为后续实验候选，默认仍为V2，不从一份已观察合同推断泛化效果。下一步冻结V4协议，集中处理检索遗漏、上下文依赖和证据集合选择；分别记录“补查找到缺失依据”和“读到但未引用”的变化，随后据此实现反例/证据核查Agent。对比必须纳入同预算单Agent补查控制，才能判断收益来自角色分工还是额外调用。独立扩大开发样本和P2完整30份基线仍待完成，当前没有多Agent效果结论。

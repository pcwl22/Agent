# P4：候选答案裁决与同初稿协议对照

## 动机与边界

前一轮严格裁决协议v2的两组都只完成1/3例，错误包括NotMentioned携带引用、修改引用却没有发现记录，以及裁决缺少引用。此次新增显式实验协议v3，将可确定的状态和引用差异交给控制器；旧v2的提示、配置和校验保持兼容。单Agent默认仍为bounded-tool-agent-v2；这里的“裁决v3”不是单Agent策略版本。

核查者只提交一个候选答案，裁决者对完整候选作选择。两者仍负责语义判断，控制器不声称自动证明合同含义。使用同一模型网关别名，不引入额外角色。

## 协议

| 阶段 | 模型提交 | 控制器负责 |
|---|---|---|
| 核查 | Entailment/Contradiction：outcome、evidence_span_ids、reason | 必须有非空、无重复、已完整读过的原文引用 |
| 核查 | NotMentioned：outcome、checked_span_ids、reason | 校验已检查段落，审计中保留；生成不带正向证据引用的最终NotMentioned决策 |
| 核查 | needs_review：outcome、reason | 生成待复核状态，不生成标签或引用 |
| 裁决 | choice=keep/adopt/review，加简短reason | 选择完整初稿、完整候选，或转人工；禁止混合改写候选 |

NotMentioned变体不能填写evidence_span_ids；显式采用不同字段，并非自动清洗非法引用。已检查段落不是“缺失的证明”，仍需模型判断覆盖是否充分；短检索没有命中不能证明NotMentioned。

控制器在交接中生成controller_changes：前后状态、标签、增加和删除的span集合。这些仅是机械差异，不命名为语义发现，也不伪造发现编号或逐条接受意见。删除引用来自已读初稿，新增引用和缺失判断的检查段落必须通过同一原文可见性校验。

keep和adopt保留完整候选及原理由，裁决理由单独留在protocol_output。review显式转为needs_review。核查建议转人工时，裁决仍可明确选择保留有依据的初稿；直接采纳该建议只能得到needs_review。协议错误、超时和配额失败不自动回退初稿，不重试非法语义输出。

**与严格v2的取舍：**v3取消人工维护的发现编号、逐条裁决和修改关联证明，只能选择整个候选，不能像v2那样综合部分发现形成第三个答案。因此这是协议整体设计比较，不是“所有语义约束不变、只缩短JSON”的单因素消融。代码校验结构、来源和选择合法性，不校验语义正确性。

## 实现与复现

- `app/verification/compact_adjudication.py`：候选联合类型、提示、机械差异和不可变候选选择。
- `app/verification/adjudication.py`：共用编排器按显式版本选择协议；默认仍v2。
- `app/verification/adjudication_runner.py`：支持一次冻结多个协议，共用一份初稿及同阶段预算。
- `eval/contract_nli/analyze_adjudication.py`：按冻结版本重放校验、核对原始响应、共享初稿和调用账本；v1仍需历史评测器。

```powershell
& ./.venv/Scripts/python.exe -m app.verification.adjudication_runner --inputs data/external/contract_nli/prepared-v1/dev_smoke/inputs.jsonl --output artifacts/verification/p4-adjudication-new-comparison --site 1 --model ministral-14b-latest --cases 3 --protocols v2 v3
& ./.venv/Scripts/python.exe -m eval.contract_nli.analyze_adjudication --dataset data/external/contract_nli/prepared-v1/dev_smoke --experiment artifacts/verification/p4-adjudication-new-comparison --output artifacts/verification/p4-adjudication-new-comparison-analysis
```

输入前3例在读取gold之前按顺序冻结。初稿只生成一次，固定顺序为initial、v2-self、v2-reviewer、v3-self、v3-reviewer；四分支逐例初稿哈希相同。self保留对话历史，reviewer只接收必要任务、原文账本和阶段交接，因此角色与上下文同时变化。分支共用初稿没有消除模型随机性、额外调用量和固定运行顺序等影响。

初稿/核查/裁决上限分别为8/4/1步、10/6/2次模型调用；整条分支共享16次工具调用和40,000原文字符额度。每组运行最多30次模型调用、4096输出token、单并发、请求间隔6秒、首次429停止后续所有分支，不切换网站。真实实际调用只计一次初稿；每个方案的归属调用分别包含初稿。

## 验证

302项本地核验测试通过，新增26项；Ruff通过。包括候选不可变选择、NotMentioned审计字段、未读/重复/布尔/空引用拒绝、禁止裁决改写或取新工具、失败不回退、预算停止、同初稿四分支完整评分、原v2历史提示哈希兼容。测试记录：`artifacts/verification/p4-adjudication-v3-tests.xml`。这些检查不代表远端CI或旧生产服务集成验收。

## 真实接口对照

运行目录：`artifacts/verification/p4-adjudication-v2-v3-paired3-20261005/`。
协议SHA-256：`b82a1aa6aeca462a6876ab16a8e9e30c3c40c091c7b437d0deaff2a06057f6d3`。
网站1的网关模型别名为`ministral-14b-latest`，没有核实其底层真实身份。全部运行完成，未发生429或传输失败，没有选择性补跑。独立评分及原文账本重放通过，四分支逐例初稿哈希一致。可提交结果见 [完整摘要](../../../eval/contract_nli/results/p4_adjudication_v2_v3_paired3_20261005.json)。

| 指标（全部3例计入分母） | 共享初稿 | v2自查 | v2新角色 | v3自查 | v3新角色 |
|---|---:|---:|---:|---:|---:|
| 完成 / 失败 | 3 / 0 | 1 / 2 | 2 / 1 | 3 / 0 | 3 / 0 |
| 标签正确 / 3 | 3 | 1 | 2 | 3 | 3 |
| 标签+证据集合联合精确正确 / 3 | 0 | 0 | 0 | 1 | 1 |
| 证据span F1 | 0.6000 | 0.2857 | 0.5000 | 0.7273 | 0.7273 |
| 新调用 | 12 | 5 | 6 | 8 | 8 |
| 含初稿的方案归属调用 | 12 | 17 | 18 | 20 | 20 |
| 新增输入token | 71,975 | 38,366 | 43,416 | 59,560 | 54,851 |
| 新增输出token | 510 | 496 | 1,690 | 596 | 766 |
| 对应运行耗时（秒） | 68.30 | 26.17 | 34.33 | 44.27 | 45.38 |

实际共39次模型调用，全部有usage；初稿只计一次，不能把四方案归属调用相加当作实际消耗。没有定价快照，费用保持null。每分支额度一致，但v3实际调用更多，因为原版部分样本提前失败；本结果不能称为等实际消耗下的效果提升。耗时为各运行独立记录，不包含组间等待或重复分摊初稿。

原v2自查的`nda-10`、`nda-11`都改变了引用却没有具体发现依据，核查阶段被拦截。v2新角色的`nda-11`在裁决接受/拒绝具体发现时未提供引用。诊断通过重放工具账本和原始响应验证得到，见分析目录`failure-diagnostics.json`；没有修改历史响应。

v3两组都在`nda-10`查到span 89，提出[89,90]，裁决选择adopt，联合精确正确从0变为1。`nda-1`保持[18,19]，相对标准集合多引用19；`nda-11`保留[39,22]，仍漏33、多22。两组最终都还有1个标准span未检索到、2个多余引用。

v3新角色在`nda-11`曾提出删除22，但裁决仍选keep；其解释认可删除的方向，与选择并不完全一致。控制器按照显式choice保留完整初稿，不根据自然语言理由另猜操作。这个案例说明，减少格式错误没有解决所有判断和选证问题。

## 决策与下一阶段

此次v3两组完成率均为3/3，支持继续扩大开发验证；不证明普遍可靠性。三个命题来自同一份反复观察过的开发合同，标准答案均为Entailment；NotMentioned和Contradiction的新协议分支只有合成测试覆盖，尚无本轮真实接口证据。固定三分类macro-F1对不存在类别仍按0计，不应把本批标签全对包装成完整三分类能力。

v3自查和新角色的最终标签、引用集合完全一致，本轮没有显示角色分工收益。新旧v2记录仍保留，默认入口不变，P4尚未验收。没有测试其他模型，也没有据此推荐某个底层模型。

下一阶段冻结当前v3，扩大到多份完整开发合同，对照初稿、自查和新角色核查。先验证未观察合同与不同标签下的完成率、证据完整性、错误修改率和真实调用量，再决定是否做独立盲查或争议补查；不再围绕这3例连续调整提示。固定顺序影响应通过预先安排的重复运行或顺序平衡处理，不能挑最好一次汇报。完整30份基线及最终test集仍是后续验收工作。

简历现在可如实描述“实现有界调查、证据核查、不可变候选裁决及可重放的同初稿对照评测”；暂不能写“多Agent显著提升准确率”。

后续已在两份完整开发合同上完成34例验证，结果整理于2026-10-06。初稿/自查/新角色标签正确22/28/24例，新角色引入3个错误标签，本页三例结果不作回写。见 [多合同验证与错误修改分析](verification_p4_expanded_2026-10-05.md)。

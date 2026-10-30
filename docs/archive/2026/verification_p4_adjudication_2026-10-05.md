# P4：结构化核查、裁决与相同初稿分叉

日期：2026-10-05。本轮将“核查结果直接覆盖初稿”改为“调查 → 结构化核查 → 裁决”，同时增加相同初稿的自查对照。保持独立实验CLI，未接入在线审查，默认单Agent版本不变。

## 三阶段职责

调查使用已冻结的V4工具Agent，输出暂定判断。核查阶段可以调用同一批文档工具，但最终必须输出`assessment`，包括具体发现`findings`和完整建议`proposal`。裁决阶段不再调用工具，逐条评估发现，再输出`adjudication`。

当前裁决协议v2的发现类型：

| 类型 | 含义 | 引用要求 |
|---|---|---|
| additional_evidence | 已找到、但初稿遗漏的必要依据 | 至少1个完整读过的span |
| counterevidence | 基于原文的反证或解释冲突 | 至少1个完整读过的span |
| irrelevant_citation | 建议删除的既有引用 | 指明对应已读span |
| coverage_gap | 尚未找到足够依据，无法确认覆盖范围 | 可为空；不能充当改判的事实依据 |

每次最多6个发现，ID为F1..F6且不可重复。模型不能借由发现中的ID获得读取权限。所有发现、裁决理由及最终答案的引用都要通过原文可见范围校验；已读过不等于语义正确。

裁决对每个发现恰好给出一次accept、reject或unresolved。具体发现的接受/拒绝也需引用已读原文。最终只能选择：

- **keep**：维持初稿标签和引用集合，允许重写简短理由。
- **revise**：有至少一个被接受的、有原文依据的发现，并确实改变标签或引用集合；新增/删除引用必须能关联到被接受的发现或裁决引用。
- **review**：不提供标签和结论引用，转为需复核。存在unresolved或接受了coverage_gap时必须走此分支。

空发现列表不能伴随标签/引用集合变更。拒绝全部发现不能改判。非法动作、未知发现ID、遗漏裁决、未读引用、无依据修正均停止，不自动改写成合法响应，也不回退初稿伪装成功。控制器只检查结构、访问权限和修改关联，不能证明模型解释正确。

## 相同初稿和费用口径

运行器先生成并保存一份initial运行，再将每例同一个初稿事件分叉到self和reviewer两组。self在核查与裁决阶段保留完整历史；reviewer使用新上下文的核查角色和新上下文的裁决角色，接收实际工具结果及结构化材料。两组的initial_event_sha256必须完全一致。

初稿只调用一次。每组事件中的attempts/model_calls只包含新核查和裁决调用，另记录reused_initial_model_calls。实际总消耗为initial+self新增+reviewer新增；比较某个完整方案时使用initial+该分支新增，明确这是归属费用，不能再把两组归属费用相加当成实际账单。网关未提供可核验单价，因此不估算人民币费用。

| 每例预算上限 | 初始调查 | 核查 | 裁决 |
|---|---:|---:|---:|
| 动作步数 | 8 | 4 | 1 |
| 模型调用（含传输重试） | 10 | 6 | 2 |
| 保守预留token | 400,000 | 400,000 | 200,000 |
| 执行时间 | 240秒 | 240秒 | 90秒 |

一个完整方案最多13步、18次调用、1,000,000保守预留token。三个阶段共享16次工具调用及40,000原文字符额度；裁决只有终态槽位，不能再查询工具。每阶段仍受全局预算、请求超时和限流门约束。此次各运行全局最多30次调用、输出最多4096token；不能与旧2048token实验直接作为等配置效果对照。

核查者能看到初稿，不是独立盲查。角色和上下文同时变化，尚未单独消融；固定顺序initial→self→reviewer也未消除时间/顺序影响。分叉只复用当前运行器刚生成的内存事件，不是通用持久化恢复接口。

## 入口和验证

```powershell
& ./.venv/Scripts/python.exe -m app.verification.adjudication_runner --inputs data/external/contract_nli/prepared-v1/dev_smoke/inputs.jsonl --output artifacts/verification/p4-adjudication-new --site 1 --model ministral-14b-latest --cases 3
& ./.venv/Scripts/python.exe -m eval.contract_nli.analyze_adjudication --dataset data/external/contract_nli/prepared-v1/dev_smoke --experiment artifacts/verification/p4-adjudication-new --output artifacts/verification/p4-adjudication-new-analysis
```

运行前冻结case顺序、配置、角色提示及推理源码哈希；单并发、每6秒最多一次请求，首次429停止后续组，不轮换网站。按输入顺序选择前3例，不根据gold选择案例。推理不读取gold，评分在全部运行结束后独立执行。

276项核验测试通过，本轮新增32项；Ruff通过。覆盖有依据修正、拒绝建议并维持初稿、无发现维持原判、未解决转人工、逐条裁决完整性、非法修改阻断、原文权限、裁决禁止额外工具、预算停止、配对初稿不被修改、429跨组停止和账本篡改检测。测试记录为`artifacts/verification/p4-adjudication-v2-tests.xml`。原V2/V3/V4单Agent及旧核查流程仍保留。

## 裁决协议v1：保留的负结果

首轮保存于`artifacts/verification/p4-adjudication-paired3-20261005/`。初稿使用12次调用，完成3例、标签正确2例；self新增5次调用，完成1例但标签错误、另2例失败；reviewer新增5次调用，3例均失败。实际共22次调用，没有429或传输错误。这是协议/约束执行失败，不能解释为完整的模型能力测量。

self两例修改了引用却给出空发现列表，触发修改关联校验。reviewer三例把missing_support写成“尚未找到依据”并提供空引用，违反了该类型的非空引用要求；其中还有NotMentioned携带引用的非法建议。唯一通过裁决的self案例仍给出错误标签，说明结构有效不等于判断正确。

v1中非空要求只在说明与Python校验中表达，未完整体现为按类型区分的JSON Schema，missing_support命名也混淆了“已找到但漏引”和“未找到”。因此v2将其改为additional_evidence，与coverage_gap分开建模，直接在Schema中加入minItems=1，并明确删除引用也必须声明发现。没有放松修改关联校验。

v1的预测、源码快照和独立摘要保留在[p4_adjudication_paired3_v1_20261005.json](../../../eval/contract_nli/results/p4_adjudication_paired3_v1_20261005.json)。旧评测器保存在原分析目录的`code/analyze_adjudication.py`，需配合该轮归档推理源码使用；当前评测器显式拒绝用v2类型解释v1运行。

## 裁决协议v2：完整重跑

本次在新目录`artifacts/verification/p4-adjudication-v2-paired3-20261005/`冻结新协议，完整运行同3例及两个分支，未选择性只补跑失败案例。v2重新生成自己的共享初稿；同一版本的两组初稿一致，但v1与v2初稿不保证一致，不能单独归因新旧差异。

运行和独立评测已结束。协议SHA-256为`2aa259be7efd2b0f69b5e68bd6070275cf35b067ee7831fd00b8adc712652b79`。两组逐例共享初稿哈希一致，没有429或传输错误，也没有自动补跑失败案例。

| 指标（全部3例保留分母） | 共享初稿 | 自查+自裁决 | 核查+新角色裁决 |
|---|---:|---:|---:|
| 完成 / 失败 | 3 / 0 | 1 / 2 | 1 / 2 |
| 标签正确 / 3 | 2 | 1 | 1 |
| 标签+证据集合联合精确正确 / 3 | 0 | 1 | 0 |
| 证据span F1 | 0.6000 | 0.5714 | 0.3333 |
| 新模型调用 | 14 | 5 | 5 |
| 含初稿的方案归属调用 | 14 | 19 | 19 |
| 新增输入 / 输出token | 86,703 / 569 | 39,970 / 711 | 37,341 / 1,505 |
| 对应运行耗时 | 80.94秒 | 26.39秒 | 30.33秒 |

本轮实际24次调用，全部有usage记录；不是将两组归属调用相加得到38次。两个版本本轮共实际执行46次调用。耗时表按三个实际运行分别记录，不将共享初稿耗时重复作为真实总耗时。

成功链路：自查组`nda-10`初稿仅引用span 90；核查报告以additional_evidence提出span 89，裁决接受F1并输出revise，最终[89,90]与标准集合一致。新角色组对同一初稿走到keep，维持[90]，标签正确但证据不完整。因此此处没有新角色相对自查的优势。

四个失败的具体原因：

- self / `nda-1`：建议中NotMentioned仍携带引用，违反业务约束。
- self / `nda-11`：改变引用却没有有原文依据的发现，未进入裁决。
- reviewer / `nda-1`：发现说明超过600字符，未进入裁决。
- reviewer / `nda-11`：进入了裁决，但接受/拒绝具体发现时未给出必要原文引用。

失败没有静默修复、截短或回退初稿；原始响应和阶段信息可在事件记录中复核。离线验证诊断保存在分析目录的`failure-diagnostics.json`。可提交摘要：[p4_adjudication_paired3_v2_20261005.json](../../../eval/contract_nli/results/p4_adjudication_paired3_v2_20261005.json)。

三个命题均来自同一份已观察开发合同，且gold都是Entailment；不能宣称三分类能力、泛化、多Agent收益或完整P4验收。v2消除了本批“missing_support空引用”这一具体症状，但总体完成率仍低，不能声称协议可靠性已达标。

## 当前决策

保留为显式实验入口，不替换默认单Agent流程。下一步优先降低协议负担并评估模型适配：让控制器承担可确定的字段生成、把语义判断与展示文字分开，比较候选模型在冻结协议下的完成率与正确率。继续保留同初稿、同预算控制及失败分母；未稳定前不扩加角色、不上线、不把实验性能力写成性能提升。独立盲查、争议补查循环、持久化恢复和扩大样本仍待完成。

后续已实现候选选择协议v3及新旧同初稿四分支比较；本页原始两轮结果保持不变。新结果与协议取舍见 [候选裁决对照](verification_p4_compact_adjudication_2026-10-05.md)。

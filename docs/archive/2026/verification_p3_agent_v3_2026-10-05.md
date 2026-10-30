# P3 单Agent V3：有界纠错与结论步骤预留

日期：2026-10-05。本轮针对上一批的两次非法工具参数和六次STEP_BUDGET停止，改进控制器；检索排序、原文、证据权限及判断语义保持不变。本轮不实现新多Agent角色。

## 改动

V3提示词明确`search_clauses`是词项重合和短语匹配，不支持Boolean AND/OR/NOT、正则或语义搜索。明确query/term最多300字符、相邻片段before/after各不超过3、分页最多8000字符等限制，避免把工具当成通用搜索引擎。

只有顶层结构正确、操作名属于允许集合的工具动作，才允许参数纠错。Pydantic给出的约束错误返回给模型，原请求不执行、不截短查询、不自动把after=4改成3。默认最多反馈2次；第三次非法参数停止为PARAMETER_REPAIR_BUDGET。每次模型生成错误参数和后续修正都消耗原有步数与模型调用额度。无额外隐藏重试。

未知工具、损坏JSON、重复字段、伪造身份字段、非法结论和错误引用不进入参数纠错循环。非法工具参数不计成工具执行，因为它们从未到达dispatcher；它们仍记入模型attempt和controller_error审计。

每步前提供controller状态：当前步、剩余步数、剩余模型/工具调用数、剩余参数纠错数及phase。最后一个允许的步骤或模型调用槽位设为final；工具调用预算耗尽后，下一次允许的模型调用同样只接受结论。模型必须使用已返回的材料提交completed或needs_review；继续请求工具则停止为FINAL_ACTION_REQUIRED，不再取回无法提交的新文字。

若传输重试意外消耗了最后一个调用槽位，控制器在响应后再次检查，禁止执行会产生未消费证据的工具动作。预算上限不提高：默认8步、10次模型调用、240秒、400,000保守预留token、16次工具调用及40,000源字符。时间、token、上下文限制仍可能使模型来不及作答；“预留”不保证必定生成有效结论，也不把预算失败变成NotMentioned。

## 版本与入口

`app/verification/agent.py`增加policy参数。V2及固定检索提示词哈希不变。根据本轮验证结果，Python调用、`agent_runner`和`compare_runner`均保持V2默认；V3需显式传入`--policy v3`，暂不升级默认流程。固定检索模式保持原策略。

```powershell
& ./.venv/Scripts/python.exe -m app.verification.agent_runner --inputs data/external/contract_nli/prepared-v1/dev_smoke/inputs.jsonl --output artifacts/verification/p3-agent-v3-new --site 1 --model ministral-14b-latest --mode agent --policy v3 --documents 1 --max-calls 170 --max-seconds 1800 --max-output-tokens 2048
```

本次预先选择输入顺序第一份合同（document_id=3）的全部17个命题，与上一批V2中相同17例比较。没有挑选单独失败案例重跑；该合同已经被开发期观察，因此不是独立留出验证。原运行和V3都保留失败/拒答分母，不能拿17例与旧34例直接排名。每6秒一次请求，首次429停止。

## 验证

核验模块188项测试通过，其中新增21项覆盖超长查询、邻居范围越界、布尔ID、纠错预算、不可纠错动作、末步/末次调用/工具额度边界、末步工具拒绝、传输重试耗尽槽位、引用可见性不被绕过、真实状态字段混淆，以及V2/固定检索提示词哈希保持不变。Ruff通过。

真实输入工具返回值和合并可见范围仍由原工具层管理；V3控制消息可以通过最后一次模型请求哈希重建，已有证据审计兼容。测试记录：`artifacts/verification/p3-agent-v3-tests.xml`。

实验协议：`artifacts/verification/p3-v3-dev1-protocol-20261005.json`。原始新运行：`artifacts/verification/p3-agent-v3-dev1-20261005/`。模型推理阶段只读取inputs，不读取gold。

## 同一17例的真实结果

所有案例都保留在分母中。V2取自上一批完整34例中的同一合同17例，重新用相同输入与gold评分；不是与整批34例直接比较。新旧输入内容和ID、旧预测/事件哈希、新版预先保存的执行配置均已核验。

| 指标 | V2同合同子集 | V3 |
|---|---:|---:|
| 标签正确 / 17 | 11 | 11 |
| 提交结论 / 17 | 15 | 13 |
| 失败 / 需复核 | 1 / 1 | 3 / 1 |
| macro-F1 | 0.4111 | 0.2933 |
| 证据span F1 | 0.5098 | 0.5652 |
| 标签+证据集合联合精确正确 / 17 | 2 | 3 |
| 模型调用 | 82 | 80 |
| 输入 / 输出token | 488,523 / 3,648 | 501,697 / 3,421 |
| 工具结果未进入后续模型请求的次数 | 1 | 0 |

V3有2例进入final阶段：`nda-8`提交明确needs_review，替代旧版STEP_BUDGET终止；`nda-7`输出结构不合法，仍记失败。此次没有触发工具参数纠错，真实链路只验证了预留阶段和约束提示；纠错路径由合成故障测试验证，不能宣称已经在真实案例中修复了越界参数。

V3的3个失败均为INVALID_AGENT_ACTION，其中模型把NotMentioned或Contradiction写入status，混淆了终态与业务标签。不会把这些响应静默修正成成功。虽然提交上下文中的标准证据召回从16/24变为18/24、没有再出现最后一次工具结果未提交，整体标签正确数仍未增加，覆盖率和macro-F1下降。因此**保留V2默认，V3仅作实验版本**；不声称可靠性、准确率或成本获得总体提升。

真实运行80次调用，没有429或传输错误。分析产物为`artifacts/verification/p3-agent-v3-dev1-20261005-analysis/`和`p3-agent-v3-dev1-20261005-evidence/`。可提交摘要：[p3_agent_v3_dev1_20261005.json](../../../eval/contract_nli/results/p3_agent_v3_dev1_20261005.json)。以上是单个已观察开发合同的一次试跑，没有统计显著性或泛化结论。

## 后续

下一轮优先简化最终输出协议，使模型输出业务判断或无法判断，由控制器生成终态，减少status与label的重复枚举及混淆；保留严格校验和明确版本，不直接把非法响应映射成正确答案。再分别评估检索/选证改进，避免同时改变过多因素。词项检索漏召回、证据集合不完整以及反例核查Agent仍待后续实现/验证。

# P3 有界单Agent与固定检索对照

日期：2026-10-04。新增独立CLI和控制器，完成小样本真实调用验证；尚未完成整个P3验收，也未实现新任务的多Agent协作。P2完整30份基线仍待补齐。

## 执行方式

`app/verification/agent.py`使用结构化JSON动作：模型每步选择一个允许的文档工具，或者提交最终判断。初始输入只有命题、文档ID、长度、片段ID/偏移和预算；完整正文留在文档工具中，按实际请求返回。运行器不读取gold，不依赖旧`app/agent.py`或私有`_stage_*`方法，没有引入新的模型框架依赖。

这是控制器解析JSON后调用本地工具的实现，没有使用供应商原生function calling。模型的格式服从能力会影响成功率；错误JSON、重复字段、未知操作或参数、截断输出均明确失败，不静默修复成另一种动作。仅连接/限流等可重试传输错误按共享预算处理，不根据语义正确性自动重试。

```mermaid
flowchart LR
    A[命题与片段位置索引] --> B[模型选择JSON动作]
    B --> C{动作类型}
    C -->|工具| D[参数与预算校验]
    D --> E[文档工具与可见区间记录]
    E --> B
    C -->|最终结论| F[判断结构与引用可见性校验]
    F --> G[completed / needs_review / failed]
    D -->|预算耗尽| G
```

控制器只接受实际返回过的完整片段作为最终引用；片段ID出现在初始索引、引用候选或模型自述中均不算读过。相邻分页可合并覆盖完整片段。最终校验独立于模型工具调用预算，避免预算耗尽后失去校验能力；它不读取新证据，也不判断引用是否在语义上支持结论。完成NotMentioned至少要读过源文本，但当前没有强制全文覆盖，因此负结论仍有检索遗漏风险。

固定检索复用同一工具、字符预算和引用校验：读取开头1200字符，按完整命题前300字符搜索前5条，读取前2条候选的相邻片段，查4个固定定义词，读取前2条候选的编号引用和至多10个目标片段。之后只调用一次模型给出结论；材料不足应返回needs_review。该策略在看本次gold前固定，属于未经召回优化的词项基线，不是成熟的语义RAG。

两种方案具有相同证据访问权限和资源上限，但实际读取的材料与消耗不同。固定方案只需一次模型调用；它的动作Schema也只展示最终结论。不能把相同上限表述为相同实际成本。

## 停止、预算与记录

默认单例最多8步、10次模型调用（包括重试）、400,000个保守预留token、240秒、16次工具调用和40,000个返回原文字符。同一工具参数最多重复2次。上下文按序列化UTF-8字节数+512估算，不是供应商精确tokenizer；超过上限明确停止，不截断合同或历史。

CLI默认单并发、请求间隔6秒、首次429熔断、全局40次模型调用和900秒上限。共享预算在等待请求间隔/冷却时也检查单例期限，未发出的请求不消耗调用预算。单次请求超时受剩余期限约束；同步传输依赖底层timeout，不承诺操作系统级强制终止。

每次实验保存输入快照、代码快照、配置和Prompt哈希、每次模型响应/usage、工具请求/结果/哈希、可见性检查、最终预测及全量会话。预算耗尽或证据不充分使用needs_review，不映射为NotMentioned；格式/接口故障使用failed。聚合outcome沿用已有运行器：有非completed案例即degraded，全部非completed则failed，具体原因以逐例status为准。独立评分器计入全部选定案例。

## 本地验证与复现

核验模块145项测试通过，其中新增32项覆盖自主动作、初始输入无正文、未读/半读引用拒绝、错误/重复JSON、截断输出、主动拒答、重复调用、各级预算、共享等待中的单例期限、迟到响应不执行工具、429/403停止队列，以及真实实验产物的独立评分兼容。测试记录为`artifacts/verification/p3-agent-tests.xml`，Ruff检查通过。

准备环境和公开数据沿用P0/P1说明。下面命令使用新的输出目录，运行前本地`.env`应配置网站1地址和密钥；不将密钥放在命令行：

```powershell
& ./.venv/Scripts/python.exe -m app.verification.agent_runner --inputs data/external/contract_nli/prepared-v1/dev_smoke/inputs.jsonl --output artifacts/verification/p3-fixed-new --site 1 --model ministral-14b-latest --mode fixed --cases 3 --max-calls 6 --max-seconds 300
& ./.venv/Scripts/python.exe -m app.verification.agent_runner --inputs data/external/contract_nli/prepared-v1/dev_smoke/inputs.jsonl --output artifacts/verification/p3-agent-new --site 1 --model ministral-14b-latest --mode agent --policy v2 --cases 3 --max-calls 30 --max-seconds 900
& ./.venv/Scripts/python.exe -m eval.contract_nli.analyze_run --dataset data/external/contract_nli/prepared-v1/dev_smoke --run artifacts/verification/p3-agent-new --output artifacts/verification/p3-agent-new-analysis
```

同一网站的两条命令应顺序运行；共享限流预算目前限于一个运行进程，不跨CLI进程协调。`--cases`按输入文件顺序取前N例，不能用gold挑选成功样本。本次是同一合同的3个命题，不是3份合同。网关模型名是请求标识，未独立确认底层模型身份。

## 真实试跑记录

网站1，请求模型名`ministral-14b-latest`，使用`dev_smoke`输入顺序前3例：`contractnli:3:nda-1`、`nda-10`、`nda-11`。四个运行的输入快照哈希相同，均来自文档3。版本调整只处理动作接口，发生在独立评分前；本次没有运行测试集或按标签选择补跑案例。

| 运行版本 | 提交结论 | needs_review / failed | 模型调用 | 本批耗时 | 标签正确 / 全部3例 |
|---|---:|---:|---:|---:|---:|
| 固定检索v1 | 1 | 2 / 0 | 3 | 13.94秒 | 0 / 3 |
| 单Agent v1 | 2 | 0 / 1 | 12 | 67.80秒 | 1 / 3 |
| 固定检索v2 | 1 | 2 / 0 | 3 | 13.91秒 | 0 / 3 |
| 单Agent v2 | 3 | 0 / 0 | 11 | 62.23秒 | 2 / 3 |

固定检索v1向模型展示了完整工具/结论Schema，2例仍请求工具，因此控制器停止。v2改为只展示结论Schema，同样2例现在明确说明检索材料不足并转复核。检索策略、语义判断要求和材料均未改变。

单Agent v1有1例返回了`{"tool":{"request":...}}`，缺少合法的顶层`kind`，被严格拒绝。v2增加工具动作与复核动作的格式示例，仍拒绝该错误格式，不做隐式兼容或语义重试。v2本次3例分别调用模型3、3、5次，实际工具操作数2、2、4；包含不同搜索词的连续检索与按ID读取，表明不是固定顺序调用工具。

单Agent v2中`nda-10`检索到片段90并提交支持判断，`nda-11`搜索后读取片段39/22/17并提交支持判断；标签均与官方gold一致。`nda-1`提交矛盾判断，与gold不一致。**全部3例的联合精确正确率为0**：即使出处可见且标签正确，证据集合仍有遗漏或额外片段。v2证据span F1为0.40；固定检索v2为0.286（拒答仍计漏检）。后续需区分检索未召回与模型选证错误。

v2单Agent网关报告输入/输出token共59,496 / 579，固定检索为18,393 / 338。没有价格快照，金额未推算。所有4次运行均无429、无传输重试；不能据此推断供应商真实配额或后续大批量稳定性。

这3例官方标签恰好全是Entailment，且属于同一合同，**不构成质量排名、统计显著性或多Agent收益证据**。迭代过程中相同开发样本被重复观察，也不属于独立留出集。保留全部版本而非仅报告最后成功记录。

可提交摘要：[p3_agent_smoke_20261004.json](../../../eval/contract_nli/results/p3_agent_smoke_20261004.json)。完整本地产物为`artifacts/verification/`下`p3-fixed-smoke3-site1-20261004`、`p3-agent-smoke3-site1-20261004`、`p3-fixed-v2-smoke3-site1-20261004`、`p3-agent-v2-smoke3-site1-20261004`及各自`-analysis`目录；原文和会话保持Git忽略。摘要关联输入/manifest/Prompt哈希、执行参数、评分和调用轨迹概况，不包含密钥或合同原文。

## 后续验收

先做固定检索的离线证据召回分析，再将完整原文、固定检索、单Agent放到同一批完整合同上评测，报告失败/拒答和实际资源消耗。当前仅为开发期接口与控制流程验证，不足以证明工具或多Agent的准确率收益。新任务的在线API、旧review()兼容、持久化恢复、多Agent独立调查与裁决均待后续阶段。

# P3 文档与证据工具基础

日期：2026-10-04。状态：7个独立工具、参数/返回值契约、预算、原文可见范围记录、审计事件及离线演示完成。尚未实现模型自主选择工具、单Agent循环或固定RAG对照，也没有多Agent效果结论。P2完整30份基线仍待验收；此处先推进不依赖外部模型服务的工程部分。

后续更新：上述状态记录的是工具基础交付时点。单Agent循环与固定检索已在下一步实现，最新工程状态及试跑记录见 [P3单Agent与对照](verification_p3_agent_2026-10-04.md)。

实现位于`app/verification/tools.py`。只接收经过校验的`VerificationInput`，不导入评测器、不读取gold、不发网络请求，不依赖旧Agent的私有阶段函数。

## 工具契约

| operation | 输入要点 | 返回与限制 |
|---|---|---|
| read_document | start、length | 原文分页，每次至多8000个Unicode字符，返回下一页偏移；不规范化换行或字符 |
| read_spans | span_ids | 最多20个完整官方片段；未知或重复ID明确报错 |
| search_clauses | query、limit | 确定性词项重合与短语匹配，最多20条；返回总匹配数和是否省略其余结果，不声称语义完备 |
| read_neighbors | span_id、before、after | 按原文位置读取前后至多3个片段，不能假定ID连续或按数值排列 |
| find_definitions | term、limit | 查找means/shall mean等定义句式和括号命名；返回候选原文，不是已经裁决的定义关系 |
| find_references | span_id、limit | 查找显式Section/Clause/Article/Paragraph编号，返回对应标题候选；保留子编号、无匹配和多义状态，每条最多20个目标候选 |
| validate_evidence | span_id、start、end、quote | 校验片段存在、偏移属于该片段、逐字匹配且引用区间曾由本工具会话返回 |

每次响应带document_id、document_sha256、call_id和版本。原文区间采用零起点、右端不含的Unicode字符偏移；保留CRLF、中文和emoji。搜索可以忽略大小写，但返回文本和引用比较都使用原文。

引用校验只证明出处与可见性，**不证明引用支持模型结论**。Agent后续仍需处理角色、条件、例外、否定和量词。通过`find_references`看到目标ID，并不等于已经读到目标正文；还需读取原文再引用。

## 预算与审计

- 每会话默认最多40次工具调用，最多返回60,000个源文本字符。错误请求也消耗调用次数，防止无界修复循环。
- 字符预算覆盖返回原文及引用提及文本，不是模型token预算，不计算控制字段的JSON字符。搜索结果数量、引用目标数量另外有硬上限。
- 超过字符预算时整次拒绝，不悄悄裁剪证据，也不把没有返回给调用者的文字记为“已读取”；调用方可请求较小分页。
- 可见区间合并重叠或相邻分页。引用必须完全落在已返回区间内；只读取一半片段不允许引用整段。
- 锁保证并发调用共享同一预算和可见范围。耗尽调用预算后返回固定终止结果，重复调用不继续增长事件列表。
- `ToolEvent`保存请求/结果哈希、操作、状态和返回字符数。演示文件另外保存完整request/result，便于复核；哈希本身不能重建原文。

参数由带operation判别字段的Pydantic联合模型验证，拒绝未知字段、任意操作、负偏移、将布尔值当ID等情况。`request_schema()`导出独立JSON Schema；尚未接入任何供应商的原生function calling接口。

## 实际验证

核验模块共113项测试通过，其中工具新增18项：Unicode与CRLF分页、非连续ID相邻片段、检索顺序、定义候选、精确节号及子条款引用、歧义目标数量上限、逐字引用、未读取证据拒绝、预算拒绝不增加可见范围、并发预算、终止事件有界等。Ruff通过。

用公开输入`contractnli:3:nda-7`执行7次离线工具调用，0次模型调用，真实引用通过、追加字符后的伪造引用被拒绝。演示的词项检索返回片段12、48、43；这只验证接口与来源追踪，不能据此宣称检索召回充分或条款判断正确。

```powershell
& ./.venv/Scripts/python.exe -m app.verification.tool_demo --inputs data/external/contract_nli/prepared-v1/dev_smoke/inputs.jsonl --case-id contractnli:3:nda-7 --output artifacts/verification/p3-tools-demo-new
```

本轮产物：`artifacts/verification/p3-tools-demo-20261004/`，包含manifest.json、transcript.json、events.json、request_schema.json。测试记录：`artifacts/verification/p3-tools-tests.xml`。这些含公开合同摘录的本地产物保持Git忽略；代码和本说明可以提交。

## 已知边界与下一步

检索是未调优的词项基线，尚无embedding、重排或固定策略召回评测。定义与引用定位是英文合同句式/标题启发式，不是完整合同解析器；缺失或多义结果必须交给后续读取和判断流程处理。共享会话的“已读取”是会话级事实，多个独立Agent若要保持独立调查，应分别建立会话，再显式传递结构化材料。

下一步建立有总轮数、模型调用、token、工具调用及字符预算的单Agent循环，并用同一组工具实现固定检索对照。成功、无结果、错误引用、预算耗尽均应有可追踪终态。继续补齐P2可靠基线后，才能做同模型、同数据、同证据权限的公平比较。

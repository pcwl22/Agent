# GLM 有界流式传输诊断

日期：2026-10-12。网站2 `glm-5.3`。本轮只计划原创短门禁及公开合同第一个命题，最多2次真实请求。

## 实现和冻结条件

新增 `bounded-sse-chat/v1` 传输与 `single-original-stream-diagnostic/v1` 入口。请求设置 `stream=true`、`stream_options.include_usage=true`、`response_format=json_object`；不使用服务端schema保证，不在流式不兼容时回退普通JSON。UTF-8、BOM、CR/LF/CRLF、注释和多行data按 [WHATWG SSE规范](https://html.spec.whatwg.org/multipage/server-sent-events.html#parsing-an-event-stream) 解析；EOF不能补全未终止事件。单choice delta、finish_reason、显式DONE和usage空choices事件采用 [Chat流式协议参考](https://developers.openai.com/api/reference/resources/chat) 的兼容格式。这些参考定义协议，不保证当前网关支持或上游身份。

传输记录仅包含封闭事件名、时间、状态码和计数。首字节可能来自保活；首delta可能只有role；reasoning只记录存在信号，正文和推理中途文本不落盘。只有收到结束标记并在预算内组装完整响应，才提交原严格JSON及逐字引文校验；完整流不等于合法判断，length/content_filter不改为stop。工具调用、拒绝、未知格式、变化的元信息、缺少结束标记均拒绝，半成品不修补。

总传输上限2MiB、单事件/行上限65536字节。单次60秒采用monotonic预算，每次read1前后检查，并将socket读超时设为剩余预算；保活不会重置预算。当前CPython3.12 urllib底层socket路径经过本地检查；DNS或单次底层操作可能超过预算，因此这不是严格毫秒级整个调用墙钟中止，超预算返回不会计为合法输出。连接断流、HTTP错误脱敏处理，不保存错误正文。

准备时核对前批GLM：7项冻结输入、完整22109字符原文、提示/schema、endpoint/model、单次4096输出及60秒预算一致，所有预览request_hash与前批相同。仅传输选项和总批次预算改变：并发1、每项1次、请求间隔至少10秒、最多2次/180秒。短门禁通过后只执行 `contractnli:13:nda-1`；其余5项从准备起就不计划执行。模型目录复用当日记录，新增GET0。网站2用户提供300次/10分钟；未知TPM和其他客户端占用，不提高并发。

## 实测

短门禁通过 **False**；批次 **stopped**，停止原因 **SHORT_PROTOCOL_GATE_FAILED**。真实推理 **1次**，未知在途0。公开命题实际收集 **0/1**，合法判断 **0/1**，标签正确 **0/1**、标签与证据集合联合精确 **0/1**。

本次短案传输完整结束，finish_reason为stop，但518字符完整正文以Markdown围栏开始并以围栏结束，严格JSON在第1行第1列解析失败，终态INVALID_AGENT_ACTION。因此没有发合同请求，没有合同语义/引文或长上下文时延观察。只读诊断记录在terminal-schema-diagnosis.json，原始完整输出和失败状态未改变，也未剥除围栏后计分。此次短案收到响应头及reasoning存在信号1.766秒，首正文9.469秒，完整流10.891秒；这是本次观察，不能说明前批非流式超时根因已解决。

以下时间为各请求开始后的秒数；“未观察到”不表示零耗时。

| 请求 | 响应头 | 首字节 | 首delta | 推理信号 | 首正文 | 完整流 | 终态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| action-smoke:amber:1 | 1.766 | 1.766 | 1.766 | 1.766 | 9.469 | 10.891 | completion / failed |

完整请求终态、失败阶段、时延及合法判断的原因见公开JSON transport_diagnostics。未完成流仅保留阶段信号，不能查看或评价其中途文本。已知usage **1条**、未知 **0条**；已知输入token **2169**、输出token **512**，价格与未知用量不按零成本计。

原固定6项计分账本仍保留，status_counts为 `{"missing": 6}`，其中5项是本轮预先未计划；6项的覆盖/零分不是本轮语义准确率估计。短门禁如失败，第一个公开命题同样未发送。开发数据已多次观察，非heldout；没有扩大样本或三标签验证。

## 验收和比较边界

**841项核验回归通过，Ruff通过**；首轮50通过/9夹具错误已修正，后续59项相关测试通过后补充断流回归并执行本次841项全量测试。覆盖真实请求体、分片UTF-8、保活预算、HTTP断流、无DONE、usage未知、凭据回显、短门禁停止、完整流但引文失败、闭合阶段审计和未知中断禁止重发。

收集期间未编辑冻结执行源码。summary/requests/score双重离线重算一致，审计API0；**2839份历史文件哈希不变**。原文工具读取账本、已读范围、原始完整输出及终态严格校验继续保留。不同时间的普通响应与流式批次不能作因果或稳定性对照；阶段事件只能支持实际已观察信号，不能区分未观察的排队、模型生成、代理缓存或上游延迟。

原始记录：`artifacts/verification/streaming-diagnostic-20261012/`。公开结果：`eval/contract_nli/results/streaming_diagnostic_20261012.json`。回归记录：`artifacts/verification/streaming-full-tests-20261012.xml`。

```powershell
.venv/Scripts/python.exe -X utf8 -m scripts.run_streaming_diagnostic audit --output artifacts/verification/streaming-diagnostic-20261012 --audit-output work/streaming-offline-recheck
```

## 下一项

先建立独立提示版本，明确仅输出可直接解析的JSON、禁止Markdown代码围栏，沿用原schema和引用门禁，另建最多2次的短案/首合同验收；不剥围栏、不修补本批、不放宽失败校验。传输短案已完成，长合同延迟仍未测得；形成可靠初稿后再做角色对照。

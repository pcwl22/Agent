# GLM 8192输出预算小批诊断

日期：2026-10-12。网站2 `glm-5.3`，沿用 `single-original-stream-low/v1`，预算标记 `extended-output-8192/v1`。

## 变化与冻结

请求 `max_tokens` 从4096提高到8192，`reasoning_effort=low` 保持；请求/单案/批次时限仍120/150/300秒。并发1、至少10秒间隔、每项1次、最多2次、所有token总预算和上下文上限保持。core.prepare与CLI增加显式8192选项，默认4096不变，只允许low及120秒组合；执行前核对冻结的输出上限。

系统及user/controller消息、schema、完整22109字符原文、来源准备、模型、endpoint、流式解析和引用/标签校验均与前批相同。所有app/eval源码哈希一致，本轮仅两个CLI/计划脚本改变。7项零API预览将max_output_tokens取回4096时request_hash与前批一致，因此证明消息一致；实际8192 request_hash不同，不能说请求指纹没有变化。保守wire_size_estimate增加4096来自输出预留，不表示输入原文增加或请求体翻倍。

输入仍冻结原创短案及同6个已观察开发命题，仅计划短案和 `contractnli:13:nda-1`；5项预先不执行。短门禁通过才发合同；原始length/content_filter或不完整流不会被改成stop，即使JSON可解析也不能作为完整判断。首次429/致命HTTP/凭据回显、服务错误窗口、未知中断停止及禁止重发保留。目录复用，新增GET0。网站2用户提供300次/10分钟，TPM和其他客户端负载未知。

## 实测

短门禁 **通过**；批次 **finished**，停止原因 **无**。真实推理 **2次**、未知在途0。唯一合同命题终态failed，原因TIMEOUT。

实际公开命题 **1/1**；严格合法判断 **0/1**、标签正确 **0/1**、标签与证据联合精确 **0/1**。以下为请求开始后秒数；未观察到不是零耗时。

| 请求 | 响应头 | 推理信号 | 首正文 | 流终止 | 终态 | 报告输出token |
| --- | --- | --- | --- | --- | --- | --- |
| action-smoke:amber:1 | 5.312 | 5.312 | 19.281 | 20.250 | completion / completed | 552 |
| contractnli:13:nda-1 | 10.515 | 10.515 | 未观察到 | 未观察到 | error / TIMEOUT | 未知 |

原始终态正文长度、finish_reason、JSON/schema状态、实际请求上限和完整流计数见公开结果transport_diagnostics。已知usage 1条、未知1条；报告输入token 2297、报告输出token 552。这是提供方报告值，非独立token审计；价格未知，未知用量不按零成本。

首字节或推理存在信号不等于正文，HTTP成功不证明参数透传或生效。推理/中途正文不落盘，只保留完整provider终态与封闭时间/计数信号；流的终止和业务判断的完整性分别检查。总流量2MiB、单事件65536字节及monotonic时限不变，保活不延长预算；DNS/底层单操作可能超过120秒墙钟，晚到完成仍拒绝。

## 比较与验收限制

前批4096/low短案22.735秒通过，合同113.625秒以length终止，正文0，报告completion_tokens=4879，超过请求4096。不能推断“4096全用于思考”或精确截断/计费口径。本批仅请求的上限改变，网关是否按相同语义执行仍未验证；不同时间的单次开发运行不能证明预算增加的因果收益、模型身份、稳定性或多Agent收益。

六项固定账本status_counts为 `{"failed": 1, "missing": 5}`，至少5项预先不计划。开发集已观察，非heldout，无三标签/多合同泛化检验；六项零分不能当作语义准确率。

**144项新增及相关回归、Ruff及格式检查通过**。新增10项覆盖实际请求仅max_tokens改变、两次请求及原消息一致、重签预算篡改拒绝、旧协议保护、可解析JSON但length仍失败、公开超时无重试/部分计分、HTTP400不回退及CLI显式匹配。Agent/传输/评测源码不变；841项历史全量记录原样保留，本轮不计作重跑。

summary/requests/score双重离线重算一致，审计API0；**3205份历史文件哈希不变**。原始账本 `artifacts/verification/streaming-8192-pilot-20261012/`；公开结果 `eval/contract_nli/results/streaming_8192_pilot_20261012.json`；回归XML `artifacts/verification/streaming-8192-tests-20261012.xml`。

```powershell
.venv/Scripts/python.exe -X utf8 -m scripts.run_streaming_diagnostic audit --output artifacts/verification/streaming-8192-pilot-20261012 --audit-output work/streaming-8192-offline-recheck
```

## 下一项

8192输出预算本次仍未交付完整合法合同判断。停止继续叠加输出/时间参数，下一项把来源改为带显式编号的完整分段视图，保留原始全文与严格逐字引文校验；先离线证明来源一致，再另建最多2次小批。来源呈现是否改善延迟与交付仍是待验证假设。

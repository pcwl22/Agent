# GLM low推理强度兼容性小批验收

日期：2026-10-12。网站2 `glm-5.3`，`single-original-stream-low/v1`。最多短门禁及首个公开命题，共2次推理。

## 实现与预先冻结

本轮仅在请求体新增 `reasoning_effort=low`，没有关闭thinking。选择依据：[GLM-5.3官方文档](https://docs.z.ai/guides/llm/glm-5.3)说明推理不能禁用，支持low/high/max、官方默认max。官方协议不证明当前网关别名的身份、默认值、参数透传或生效；上一批未发送effort参数，不能将其称为已测max条件。HTTP成功也不能证明low被执行。

新增固定low传输子类和冻结协议，SSE解析/预算/终态不变；旧配置仍省略effort参数。CLI显式 `--prompt-version json-only --request-timeout 120 --reasoning-effort low` 才能选本协议，默认不变；错误参数组合或冻结版本不符在请求前拒绝。没有任意请求体覆盖、参数拒绝自动回退或模型轮换。

与上一批逐项核对：模型、endpoint、system/user/controller消息、schema、完整22109字符原文、预算元信息与120/150/300秒请求/单案/批次上限均相同。7项零API预览request_hash完全一致，只有body_options及其hash/字节估算因low选项改变。Agent、来源准备、schema和评测源码哈希保持；仅两个传输桥支持固定子类选项、两个计划/CLI脚本支持协议选择，新增low模块。

完整6项开发命题和原创短案均冻结，仅计划短案及 `contractnli:13:nda-1`，另5项预先不执行。并发1、至少10秒间隔、每项1次、4096最大输出、最多2次/300秒；短门禁通过才发合同。首次429/致命HTTP/凭据回显、服务错误窗口和未知中断停止规则保留。目录复用，新增GET0。网站2用户配额300次/10分钟，TPM及其他客户端流量未知。

## 实测结果

短门禁 **通过**；批次 **finished**，停止原因 **无**。真实推理 **2次**、未知在途0。唯一计划合同终态failed，原因OUTPUT_NOT_COMPLETE。

合同本次在113.625秒收到了结束标记和usage，但finish_reason=length，正文长度0、正文delta数0，只有推理存在信号；因此是流式终止已收到、生成未完整交付，而不是本次120秒超时。请求最大输出4096，网关报告completion_tokens=4879、prompt_tokens=11641；报告数量超过请求上限，不能据此声称“4096 token全部用于思考”，也不能推定准确的上游截断/计费规则。已知用量指提供方报告值，不是独立token审计。只读诊断在output-limit-diagnosis.json，原始响应与严格失败保持不变。

公开样本实际收集 **1/1**；严格合法判断 **0/1**、标签正确 **0/1**、标签与证据集合联合精确 **0/1**。完整返回的JSON/schema结构和原引用逐字检查在公开JSON transport_diagnostics中；检查只读，不修改引用或计分。

时间为请求开始后秒数；未观察到不等于零耗时。

| 请求 | 响应头 | 首字节 | 推理信号 | 首正文 | 完整流 | 终态 |
| --- | --- | --- | --- | --- | --- | --- |
| action-smoke:amber:1 | 4.157 | 4.157 | 4.157 | 21.172 | 22.735 | completion / completed |
| contractnli:13:nda-1 | 7.156 | 7.172 | 7.172 | 未观察到 | 113.625 | completion / failed |

已知usage 2条、未知0条；已知输入token 13938、输出token 5573。价格未知，未知用量不按零成本。保活、role或推理信号不算正文；只保存完整终态正文和封闭阶段元信息，不保存推理/中途正文。未到结束标记、超预算、length截断、未知格式、围栏及虚构引用仍失败，半成品不修补。

原2MiB总流量/65536字节单事件上限和monotonic预算保持，保活不能重置时限。DNS或单次底层操作可能超过墙钟120秒，晚到完成不会成为合法判断。源码在收集期间没有改动。

## 比较与验证边界

上一批未指定effort，短案86.110秒完整通过，合同约13.172秒收到推理信号但120秒无正文超时；本批结果如上。不同时间、一个开发合同及一个命题不能证明参数降延迟/提高正确率的因果效果，不能认证上游模型或网关参数生效，也不代表长时稳定性。

六项固定账本status_counts为 `{"failed": 1, "missing": 5}`，至少5项预先不执行，不把六项分母零分当作语义准确率。开发集已观察，非heldout，无三标签/多合同或多Agent收益证据。

**134项新增及相关回归、Ruff和格式检查通过**。新增9项覆盖实际请求仅多low字段且消息完全相同、body绑定篡改拒绝、HTTP400立即停止不回退不保存错误正文、围栏和虚构引文失败、CLI显式组合和禁止60秒low协议。旧120秒/60秒流式、平铺/单原文协议、五家族范围、用量未知与中断防重发回归保持。841项历史全量结果原样保留，本轮不计为重跑。

summary/requests/score双重离线重算一致，审计API0；**3112份历史文件哈希不变**。原始账本 `artifacts/verification/streaming-low-pilot-20261012/`，公开结果 `eval/contract_nli/results/streaming_low_pilot_20261012.json`，回归XML `artifacts/verification/streaming-low-tests-20261012.xml`。

```powershell
.venv/Scripts/python.exe -X utf8 -m scripts.run_streaming_diagnostic audit --output artifacts/verification/streaming-low-pilot-20261012 --audit-output work/streaming-low-offline-recheck
```

## 下一项

本次合同流以length终止，正文为空，严格失败原因OUTPUT_NOT_COMPLETE。下一项保持同模型、low选项、提示、完整合同及120/150/300秒时限，仅将请求最大输出从4096提高到8192，另建最多2次短门禁/首命题预算诊断；不提高超时，不把截断或半成品计分。网关输出上限与usage口径尚未确认，不承诺该变化能交付判断。

下一项参数依据：[官方Chat API参考](https://docs.z.ai/api-reference/llm/chat-completion)将max_tokens定义为输出token上限，文档支持范围覆盖8192；这不证明当前网关按相同语义透传或计数。该诊断仍有120秒上限，可能在更多输出完成前超时，结果按失败保留；不预设多Agent或效果收益。方案记录在next-output-budget-plan.json，参数方案API调用0。

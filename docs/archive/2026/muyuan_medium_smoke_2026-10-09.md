# Muyuan 的 Mistral Medium 接入小批验证

日期：2026-10-09。使用用户已提供的渠道及本地私有凭据。本批与此前 `mistral-large-4` HTTP503 的批次独立，不重发旧请求。

选择依据：再次读取 `https://muyuan.do/v1/models` 成功，目录仍包含30个唯一ID；`mistral-medium-latest` 在其中。Mistral [官方聊天示例](https://docs.mistral.ai/studio/conversations/chat-completion) 使用该别名，[结构化输出文档](https://docs.mistral.ai/studio/conversations/structured-output) 说明JSON模式及提示要求。官方资料用于选择聊天候选和请求格式，不能证明此网关的上游身份或承诺其服务能力。浏览工具访问渠道首页时返回403，未取得该渠道的公开限制或故障说明；这与实际API测试结果分开记录。

发送前冻结两项原创合成任务、随机验证码、预期答案、模型、请求参数和源码。短任务精确校验随机nonce、19+23=42以及 `evidence_span_ids=[7]`；长任务包含650条记录，提取开头/中间/末尾的3组验证码及记录编号。只在前项精确通过且 `finish_reason=stop` 时发送后项。串行、间隔至少10秒、短/长超时60/120秒、输出上限4096 tokens、temperature=0、非流式、JSON模式；错误或精度失败停止，不重试、不轮换模型。

| 项目 | 本轮观察 |
| --- | --- |
| 模型目录 | 成功，约1.047秒，30个ID |
| 短JSON任务 | HTTP200，2.062秒，所有字段精确正确，正常结束 |
| 650条记录提取 | HTTP200，5.750秒，3组验证码及编号3/325/646均精确正确，正常结束 |
| 已发送推理 / 未发送 / 未知在途 | 2 / 0 / 0 |
| Provider报告的token总计 | 输入18,317；输出125；合计18,442 |
| 费用 | 未估算，没有可信计价及账单依据 |

结论：该候选通过本轮两项合成接入检查，可进入公开合同开发样本上的下一阶段验证。每项只有一次观察，不能估计总体成功率、长期稳定性、真实上下文上限，也不构成合同判断或多Agent收益结论。返回的模型名称是服务端自报。响应头时间包含本地、网络和服务端等待；这不是首token延迟或模型推理耗时。

已将冻结计划和源码哈希、请求意图、收据、阶段轨迹保存到 `artifacts/verification/muyuan-medium-smoke-20261009/`。独立离线解析原始内容复算答案、类型及正常终止状态，两项一致；重复离线复核未发送API，105份先前冻结文件保持不变。两份本地执行/复核脚本静态检查通过；公开产物密钥扫描0命中。没有修改生产推理代码，没有重跑此前全量核验测试。

后续独立私有profile已准备在Git忽略的 `work/muyuan-medium-20261009.env`，显式模型为 `mistral-medium-latest`，地址为 `https://muyuan.do/v1`。profile字段检查仅证明配置完整，自身 `inference_verified=false` 不会读取或代替实测结果；实测验收记录在下列公开JSON。既有 `.env`、官方 `.env.direct` 和在线默认模型没有升级。

公开结果：[muyuan_medium_smoke_20261009.json](../../../eval/contract_nli/results/muyuan_medium_smoke_20261009.json)。前次结果：[Large HTTP503](muyuan_channel_smoke_2026-10-09.md)。

下一阶段：使用该私有profile，为公开ContractNLI开发样本冻结独立小批；先检查完整原文基线的协议完成、标签和证据联合正确率，再运行相同初稿、相同预算的自查与新角色核查对照。开发期观察与正式测试分开，实际调用数和未知usage保留；只有真实结果支持时才写多Agent收益。

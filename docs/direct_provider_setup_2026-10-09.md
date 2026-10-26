# 官方直连接入准备

原生动作路线更新（2026-10-10）：新增独立短合成验收命令及32项相关离线测试；为该路线准备 `.env.direct.actions` 官方Mistral模板，尚缺密钥，真实调用0。原DeepSeek配置保留，但当前原生适配尚未实现其思考模式及严格schema要求，不能仅填密钥后直接用于该探测。见 [直连动作链路验收](direct_action_chain_gate_2026-10-10.md)。以下JSON路线与历史配置说明保留。

最新记录：同渠道独立选择 `mistral-medium-latest` 后，短JSON与650条记录提取均精确通过；已准备独立私有profile进入合同开发小批。该网关仍不视为官方直连，官方DeepSeek profile仍未填写。见 [Medium探测](muyuan_medium_smoke_2026-10-09.md)。

后续记录：用户提供 `https://muyuan.do` 渠道，已单独保存私有profile并测试；目录读取成功，所选 `mistral-large-4` 推理HTTP503，未验收通过。它没有替换本文件的DeepSeek配置；见 [渠道探测](muyuan_channel_smoke_2026-10-09.md)。以下保留此前官方配置准备记录。

日期：2026-10-09。用户已选择新增官方或稳定直连接口。当前本地没有直连密钥；本轮官方API请求为0，配置准备不等于接口或模型效果已验证。

先按项目已有的DeepSeek兼容路径准备。当前官方JSON输出示例使用 `deepseek-flash`、基础地址 `https://api.deepseek.com`及 `response_format={"type":"json_object"}`，见 [DeepSeek官方JSON输出文档](https://api-docs.deepseek.com/guides/json_mode/)。没有沿用本地旧 `deepseek-chat`别名。用户可换成另一个稳定兼容服务，但它同样需要独立验证，不能默认视为可靠。

本地私有配置已生成：[.env.direct](../.env.direct)。公开模板为 [.env.direct.example](../.env.direct.example)。私有文件已加入Git忽略规则，不改现有 `.env`或线上默认模型。

```dotenv
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-flash
LLM_API_KEY=
```

只需在本地私有文件的 `LLM_API_KEY=` 后填写该接口的密钥，无需在聊天中发送。若采用其他供应商，同时改基础地址和模型ID；基础地址不含 `/chat/completions`，需HTTPS且不含用户口令、query或fragment。

检查入口只读、调用数为0，不加载生产 `.env`或合并进程凭据，也不展开 `${...}`环境变量占位符：

```powershell
.venv/Scripts/python.exe -m scripts.check_direct_provider --env-file .env.direct
```

当前结果：`configuration_complete=false`，缺少 `LLM_API_KEY`。配置完整后仍显示 `inference_verified=false`，不会仅凭字段齐全宣称接口可用。

后续实施：读取实际官方模型目录和服务能力；为独立直连探测冻结消息、模型、推理模式、输出上限、超时、预算及停止规则；保留阶段与请求账本，再决定是否开始新批合同对照。不要直接把私有profile带入历史冻结实验。

当前官方文档说明DeepSeek默认启用thinking，JSON有效也不保证字段或证据编号正确；新实验需显式冻结推理模式，不能把未显式控制的默认当作跨模型等价条件。见 [官方thinking模式说明](https://api-docs.deepseek.com/guides/thinking_mode/)。本轮没有声称已实现模式切换或已发出直连推理请求。

相关诊断：[请求阶段与Ministral记录](provider_phases_2026-10-09.md)、[之前候选接口结果](provider_candidate_2026-10-09.md)。

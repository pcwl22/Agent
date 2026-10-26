# GLM 单次原文协议交叉验收

日期：2026-10-12。固定网站2 `glm-5.3`，以相同 `flat-single-original-source/v1`、相同6个已观察开发命题和预算，独立验证长任务可执行性。

## 冻结与实现

验证入口增加 `--model glm-5.3` 的显式选项。默认仍为Grok；只有单次原文协议允许此GLM候选，旧平铺协议保持原候选限制。家族白名单、目录中的准确ID及冻结配置仍被检查；模型不符在请求前拒绝，不按错误自动换模型。

本轮推理代码中的原文呈现、提示、schema、逐字引文、证据可见性、可选完整段落位置和缺失检查门禁均未改变。准备时核对前批Grok：inputs SHA、全部7项顺序、提示/schema/传输设置、预算完全相同，唯请求模型为GLM；同时记录前批计划与停止状态哈希。两批是不同时间的开发运行，不能据此排名或认证上游模型身份。

原创101字符短门禁1项，通过后才执行合同13的同6项命题。完整22109字符原文只提交一次，长请求估算仍51038—51070字节。配置：单并发、至少10秒间隔、每项1次尝试、60秒请求超时、4096最大输出、总最多7次/600秒。首个429、致命HTTP、凭据回显或最近5次3次服务错误停止；未知中断禁止重发。复用当日记录的目录，新增GET为0；网站2用户提供配额300次/10分钟，不提高并发，不推断TPM或其他客户端流量。

## 真实结果

短门禁通过 **True**；批次状态 **stopped**，停止原因 **SERVICE_ERROR_CIRCUIT_OPEN**。真实推理 **4次**，未知在途0。

合同终态收集3/6，合法完成 **0/6**、标签正确 **0/6**、标签与证据联合精确正确 **0/6**，正向证据精确匹配 **0/4**。全文实际提交3/6。合同响应没有可选位置字段的实测检查；位置校验由离线回归覆盖。失败及未执行保留在固定6项分母；若没有合同判断，零分表示交付不可用，不能当作已测得语义准确率。

| 命题 | 状态 | 标准标签 | 判断标签 | 标签正确 | 联合精确 |
| --- | --- | --- | --- | --- | --- |
| contractnli:13:nda-1 | failed | Entailment | 无判断 | 否 | 否 |
| contractnli:13:nda-10 | failed | NotMentioned | 无判断 | 否 | 否 |
| contractnli:13:nda-11 | failed | NotMentioned | 无判断 | 否 | 否 |
| contractnli:13:nda-12 | missing | Entailment | 无判断 | 否 | 否 |
| contractnli:13:nda-13 | missing | Entailment | 无判断 | 否 | 否 |
| contractnli:13:nda-15 | missing | Entailment | 无判断 | 否 | 否 |

已知用量1条、未知用量3条，已知输入token 1903、输出token 513。实际价格未知，未知用量不计作零成本。逐项传输阶段与耗时在公开结果的transport_diagnostics中。

## 比较边界

前批Grok短门禁通过，合同0/6合法，3项等待响应头超时、3项未发送，共4次推理。本批GLM合同0/6合法。结果只反映两次具体运行，不证明某模型更好、提示改进的因果、长时稳定性或多Agent效益。公开开发集已被观察，仅4项Entailment、2项NotMentioned、无Contradiction；没有heldout声明。全文覆盖证明可获得性，精确引文证明来源身份，均不保证语义和证据完整。

## 工程验收与复现

75项新增及相关回归、Ruff通过；本轮只变更CLI候选选择和冻结候选校验，核心Agent、提示、schema及原文模块的哈希与前批一致。包含GLM显式选择、错误模型拒绝、旧协议候选限制、短门禁、跨模型禁止回退、服务停止、原文单次呈现及已读引用门禁。上一阶段802项全量核验结果作为历史记录保留，本轮不将其重复计作新测试。

两次独立审计summary、requests和score完全一致，审计API0；2749份历史文件哈希保持不变。原始记录 `artifacts/verification/glm-single-source-pilot-20261012/`，公开结果 `eval/contract_nli/results/glm_single_source_pilot_20261012.json`，回归XML `artifacts/verification/glm-single-source-tests-20261012.xml`。批次未恢复、修补或重发。

```powershell
.venv/Scripts/python.exe -X utf8 -m scripts.run_single_source_pilot audit --output artifacts/verification/glm-single-source-pilot-20261012 --audit-output work/glm-single-source-offline-recheck
```

## 下一项

下一项改为有界流式响应诊断，用同一完整原文任务观察响应头和首个内容到达时间，区分等待整体生成与连接/上游等待；保持引用校验和停止预算。流式支持及根因尚未验证，本批不补跑，也不继续无边界换模型。

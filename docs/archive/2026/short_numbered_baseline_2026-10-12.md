# 三合同六命题短文基线验收

日期：2026-10-12。网站2 `glm-5.3`，`numbered-original-stream-low/v1`，开发集按长度预选；没有内部材料。

## 选样、冻结和来源

使用上一步已落盘的next-short-cohort-plan.json，保持其原始hash与“proposed_not_executed”状态，本批另建执行账本。选择仅访问inputs.jsonl：按原始输入顺序，前3份原文不超过6000字符的合同，每份前2个命题，不读gold、不按模型成功/标签/证据筛选。61份输入合同有9份符合长度条件，选中14/15/39，长度5516/4912/5837字符，原证据编号数23/35/65，各取nda-1和nda-10。长度为字符数，非token数。

网络前冻结原始短门禁和全部6个公开命题。7项模型视图逐字拼接等于完整原文并核对SHA；连续不重叠片段保留空白、未编号间隙、CRLF、Unicode；每个原证据段逐字重建通过，保留原ID，不产生新编号。编号视图建立来源身份/可获得性，不能证明语义支持或证据完整。

模型、endpoint、编号来源提示、JSON schema、low/8192输出参数、120秒请求和150秒单案预算与前批编号长文保持一致；原始短门禁请求hash相同。改变公开样本、计划执行范围、最多请求2→7和整批300→1200秒。并发1、间隔至少10秒、每项1次。复用已有目录记录，无新增/models请求；用户提供网站2 300次/10分钟限制，不推断TPM或其他客户端额度。

短门禁未通过不发公开样本，首次429/致命HTTP/凭据回显、最近5次中3次服务错误、未知在途中断停止；不修补半成品、去除代码围栏、猜测引文编号或补发。运行期间冻结源码，gold只在收集结束、逐条离线回放后由评测器读取。

## 真实结果

短门禁 **未通过**；批次 **stopped**，停止原因 **SHORT_PROTOCOL_GATE_FAILED**。实际推理 **1次**，未知在途0，新增目录GET0；公开命题收集 **0/6**，完整来源观察 **0/6**。

严格合法判断 **0/6**，标签正确 **0/6**，标签与完整证据集合联合精确 **0/6**。所有失败和未执行项保留在6项分母，不能把完整流交付、合法引文和语义正确混为一个指标。正类证据指标覆盖1个命题：precision=0.0，recall=0.0，集合exact_match=0.0。NotMentioned须引用为空且有完整已读编号检查，空引文不代表正类证据成功。

本批公开推理观察数为0；零观察时上述零分仅为固定分母账本统计，**不表示模型合同语义准确率为0**。评测器事后读取的六项gold为1个Entailment、5个NotMentioned，没有Contradiction；不能支持三标签或正类证据完整性结论。

| 命题 | 终态 | gold标签 | 预测标签 | gold编号 | 预测编号 | 标签正确 | 联合精确 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| contractnli:14:nda-1 | missing | NotMentioned | 无 | [] | [] | 否 | 否 |
| contractnli:14:nda-10 | missing | NotMentioned | 无 | [] | [] | 否 | 否 |
| contractnli:15:nda-1 | missing | Entailment | 无 | [11] | [] | 否 | 否 |
| contractnli:15:nda-10 | missing | NotMentioned | 无 | [] | [] | 否 | 否 |
| contractnli:39:nda-1 | missing | NotMentioned | 无 | [] | [] | 否 | 否 |
| contractnli:39:nda-10 | missing | NotMentioned | 无 | [] | [] | 否 | 否 |

标准答案由离线评测器在收集结束后读取；原引用和完整终态仍保存在原始账本，没有据gold更改回答。

时间为请求开始后秒数，未观察到不等于0。推理信号和正文分别计时，DONE/stop与业务通过分别检查；length、格式或来源失败仍保留失败。

| 请求 | 响应头 | 推理信号 | 首正文 | 流终止 | 终态 | 报告输出token |
| --- | --- | --- | --- | --- | --- | --- |
| action-smoke:amber:1 | 25.921 | 25.937 | 未观察到 | 未观察到 | error / TIMEOUT | 未知 |

usage已知0条，未知1条；提供方报告输入token None、输出token None，价格未知，未知用量不当作零成本。报告值非独立token/计费审计；HTTP接收low参数不证明上游执行，模型别名不验证上游身份。推理与中途正文不落盘，仅保存完整provider终态与封闭阶段元信息；monotonic、2MiB总流量和65536字节单事件界限保持，保活不延长时限；DNS/单次底层操作可能超过请求时限墙钟，晚到完成仍拒绝。

## 门禁、回归与限制

角色对照门禁 **未通过**，条件为原短门禁通过且6/6初稿满足严格来源/格式协议，标签与证据正确率另算。**本批没有角色调用，不产生多Agent收益结论。** 3份开发合同、每份2个命题，不是完整17命题基准或heldout；此前开发数据已有观察，不能声称未见样本。长度选样与前批22109字符合同不同，旧长文120秒无正文失败完整保留，不能用本批证明长文能力、呈现方式的因果收益或稳定性。

**246项新增及相关回归、Ruff和格式检查通过**，新增22项验证长度阈值/输入顺序、选样不读gold、来源一致性、实际7次SSE、三合同独立回放、短门禁失败、服务熔断、来源错误固定分母、重新hash的选样/预算篡改、旧诊断维持2次和未知中断防重发。旧841项全量记录仅保留，不计作本轮重跑。

summary/requests/score双重独立离线重算一致，审计API0，**3389份历史文件hash不变**。账本：artifacts/verification/short-numbered-baseline-20261012/；公开结果：eval/contract_nli/results/short_numbered_baseline_20261012.json；回归XML：artifacts/verification/short-numbered-baseline-tests-20261012.xml。

```powershell
.venv/Scripts/python.exe -X utf8 -m scripts.run_short_numbered_baseline audit --output artifacts/verification/short-numbered-baseline-20261012 --audit-output work/short-numbered-offline-recheck
```

## 下一项

短门禁未通过，本批停止公开合同和角色效果验证，原样保留，不自动补跑或轮换模型。下一项先适配编号来源的自查/独立审查/不可变候选裁决，完成离线协议、状态机与回放验收；网络交付另设新批门禁，真实角色收益仍需完整配对。具体见 [角色实现计划](numbered_agent_roles_plan_2026-10-12.md)。

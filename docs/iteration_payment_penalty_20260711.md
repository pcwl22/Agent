# 合同驱动规则版本迭代：违约金总额比例

状态：已晋级

## 输入合同

- 文件：`samples/payment_penalty_contract.txt`
- 报告：`rpt-38f4f393417d445abda64ab54054918a`
- 合同条款：第四条违约责任，合同总金额 35% 的违约金约定
- 目标规则：`R-PATTERN-PENALTY-RATE-TOTAL`

## Maker-checker

- maker：`contract-maker-1`，凭证 `local-maker`
- checker：`evaluation-checker-1`，凭证 `local-checker`
- 真实样本：`real-fa519feda1`
- 标签状态：`verified`
- 数据划分：`validation`
- maker 与 checker 为不同 actor，未绕过独立验证约束。

## 受治理迭代

- 候选：`cand-761ab88e71`
- 迭代：`iter-54a4e62184a9`
- 模式：`manual`
- 基线规则 revision：13
- 评估用例：45
- 基线与候选：均为 45/45 通过，平均召回率 100%
- 漏报、违规命中、意外命中和失败增量：均为 0
- 质量门禁：全部通过
- 评估数据集根摘要：`0b650343fbcf12a1728f8e8d06d7faab2a18809af90a879a68a855dabf5a95fe`
- 评估 artifact 摘要：`956ff61f8a7c5dae1958bd71c33ace7032a5ec346ca7c70727e9479cd7794670`
- checker 审批结果：`promoted`
- 晋级版本：`rules-20260710-184636-4d4c26`
- 生产 runtime revision：14

候选证据与真实 validation 样本指纹重合，因此该样本按隔离策略从本次门禁数据集中排除，
避免使用候选自身证据证明候选有效。门禁使用 45 条独立内置完整标签用例。

初始验证样本只包含单条违约责任条款，升级为完整标签后会因片段缺少其他合同结构而产生
未标注命中。复验阶段已将 `real-fa519feda1` 更新为完整
`samples/payment_penalty_contract.txt` 文本，并补齐该报告实际命中的 4 条确定性规则，再由
`evaluation-checker-1` 重新验证。当前真实样本评估为 1/1 通过，漏报、违规和未标注命中均为 0。

## 晋级后回归

- 企业离线评估：50/50 通过
- micro/macro recall：100%
- micro/macro precision：100%
- must-not 违规：0
- smoke：250/250 通过
- smoke P95：11.6 ms

## 回滚

如后续观察发现回归，使用 checker/release-manager 凭证调用：

```http
POST /iterations/iter-54a4e62184a9/rollback
X-API-Key: <local-checker plaintext key from the gitignored .env>
Content-Type: application/json

{"actor":"evaluation-checker-1","reason":"post-promotion regression"}
```

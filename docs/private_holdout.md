# 私有 holdout 的准备与受控发布

当前没有可用于验收的真实人工标注样本，`PRIVATE_HOLDOUT_B64` 未配置。
这意味着受控发布尚未具备验收条件。公开 70 条评估、250 条 smoke、示例知识库、
手工编写的测试合同，以及已有 validation 数据都不能改名充当真实 holdout。

## 数据准备

1. 收集获准使用的真实合同并脱敏，保留可追溯的 `source_refs`。在调优前划分
   独立保留集；这些合同不得用于规则修改、提示词调优或候选筛选。
2. 标注者通过现有真实样本流程完整标注所有适用规则，记录审查视角。
   标签不得从模型/规则预测直接派生。另一名具有验证权限的人员独立复核，
   通过现有 verify 接口将正确指纹的样本置为 `complete/verified`、`split=holdout`。
   导出工具不会生成标签、补造身份或更改样本 split。
3. 数据负责人确认来源及未参与调优的事实，在仓库外或 `data/secrets/` 内保存
   一份 UTF-8 JSON 声明。字段如下；值必须来自实际记录，不能照抄示例身份：

   ```json
   {
     "schema": "contract-agent-private-holdout-attestation/v1",
     "tenant_id": "实际租户",
     "sample_ids": ["该租户全部合格 holdout 的实际 sample_id"],
     "real_contracts": true,
     "never_used_for_tuning": true,
     "approved_by": "实际数据负责人",
     "approved_at": "实际审批时间，ISO 8601 且带时区"
   }
   ```

软件可以校验记录一致性，无法证明合同或人工操作的真实性；这份声明需要负责人
承担真实性审查。已有数据上的 `verified` 字样本身不构成真实来源证明。

## 导出与配置

以下命令仅在数据准备完成后运行。使用配置了目标数据库的环境，显式选择租户：

```powershell
python scripts/private_holdout.py export --tenant-id YOUR_TENANT --suite-id private-contracts --version 1 --attestation data/secrets/holdout-attestation.json --output data/secrets/private-holdout.json
python scripts/private_holdout.py validate --input data/secrets/private-holdout.json
python scripts/private_holdout.py upload --input data/secrets/private-holdout.json --repo pcwl22/Agent
```

导出只读取该租户的数据。声明必须与导出的 holdout ID 集合完全一致；无数据、
来源缺失、标签不完整、预测派生、同人复核、时间无效、指纹不符、重复合同或
与公开 benchmark 正文重合都会失败。export 不会覆盖已有文件；只允许仓库外或
Git 忽略的位置，POSIX 文件权限为 0600。Windows 目录应使用受保护的用户 ACL。

upload 再次校验，用标准输入将 Base64 数据交给 `gh secret set`，不会把正文、
标签或 Secret 值写入终端或命令参数。日志只包含样本数和编码长度。
编码超过 GitHub 单个 Secret 的 48 KiB 限制会拒绝；应另行接入有权限控制的私有
制品存储，不能通过删减标签、重复少量样本或压缩评估范围来冒充完整验收。

`Release Quality` 的手动 `governed-release-gate` 会依次检查 Secret 存在、来源和
复核证据、数据指纹，然后运行正式 release 评估。失败时继续阻止发布。
私有文件只写入 runner 临时目录，并在评估后清理；上传的 SBOM 不包含它。
本工具不保证样本规模或领域覆盖足够，业务验收仍需预先约定代表性及覆盖标准。

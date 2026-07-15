# 企业规则 Artifact 签名规格

状态：已完成  
范围：规则迭代晋级、回滚、运行时同步与审查报告追溯  
冻结边界：不得修改 `app/agent.py` 的合同审查核心流程。

## 1. 目标

每个被激活的规则版本必须能证明以下内容属于同一个不可替换的发布 artifact：

- 完整规则 snapshot；
- 目标 `version_id` 与父版本 `parent_version_id`；
- 评估使用的生产基线 revision；
- iteration id；
- 隔离评估结果 artifact 的 SHA-256 摘要。

签名采用 Ed25519。签名覆盖 canonical JSON manifest，manifest 使用 UTF-8、键排序、
无多余空白的确定性序列化。数据库 schema 不增加列，manifest、摘要和签名信封保存在
`rule_versions.payload` JSONB 中。

## 2. 信任与配置

配置项：

- `RULE_ARTIFACT_SIGNING_KEY_ID`
- `RULE_ARTIFACT_SIGNING_PRIVATE_KEY_BASE64`
- `RULE_ARTIFACT_SIGNING_PUBLIC_KEY_BASE64`
- `RULE_ARTIFACT_SIGNING_PRIVATE_KEY_FILE`
- `RULE_ARTIFACT_SIGNING_PUBLIC_KEY_FILE`

Base64 配置使用 Ed25519 raw key bytes；文件配置使用 PKCS#8 PEM 私钥和
SubjectPublicKeyInfo PEM 公钥。生产环境晋级或回滚缺少完整、匹配且有效的签名配置时必须
fail closed。开发环境在签名配置全部为空时可以生成显式
`status=unsigned` 信封；部分配置、伪造 `status=signed`、错误 key id 或无效签名均拒绝。

生产部署优先使用文件配置，文件内容为 PKCS#8 PEM 私钥和 SubjectPublicKeyInfo PEM 公钥。
相对路径以应用工作目录解析。Base64 与文件配置互斥，不能为同一种密钥同时配置两种来源；
私钥文件应只对服务账号可读，worker 只验签时仅分发公钥文件。

## 3. 发布事务

`approve_iteration` 先构建最终 snapshot 和 manifest，再签名形成 version payload。
PostgreSQL 晋级事务在写入 `rule_versions`、更新 `rule_runtime_state`、接受 candidate 和更新
iteration 之前，重新验证 manifest digest、snapshot digest 和 Ed25519 签名。任一验证失败
时事务不得产生任何状态变化。

回滚生成一个新的、同样受签名保护的规则版本，不允许通过回滚路径激活未验证 snapshot。

## 4. 运行时消费

API 与 worker 在将共享 runtime snapshot 应用到 RuleEngine 前，按 `active_version_id` 读取
版本并验证：

1. active version payload 的签名信封；
2. manifest digest；
3. manifest 中 snapshot digest 与 runtime snapshot 一致。

历史状态仅在 `active_version_id=null` 时按 legacy runtime 兼容；非空版本不得静默降级为
legacy。该兼容仅限开发环境；生产环境的空 runtime 或 legacy runtime 均 fail-closed，并要求
通过受治理的 signed baseline 初始化。开发环境可消费明确的 unsigned 信封，生产环境拒绝
unsigned。

## 5. 可追溯性

- iteration 晋级记录、事件和审计 detail 保存 `artifact_manifest_sha256`；
- ReviewReport 保存本次审查实际使用的规则 artifact digest、状态和 key id；
- legacy runtime 报告保存运行时 snapshot digest，并明确标记 `legacy`。

## 6. 验收标准

- canonical digest 不受字典插入顺序影响；
- snapshot、manifest、signature 任一字节篡改均拒绝；
- 错误 public key 和 key id 均拒绝；
- PEM 文件密钥可完成签名和验签，文件缺失、格式错误或与 Base64 混配均拒绝；
- 生产无签名配置不能晋级；
- PostgreSQL 验证失败时 version/runtime/candidate/iteration 均不变化；
- 同步 runtime 先验签再应用；
- 报告和 iteration 可查询到所用 artifact digest。

## 7. 生产验收记录

2026-07-11 已完成文件化密钥生产切换：

- key id：`rules-prod-2026-07`；
- signed iteration：`iter-aa401743bd7d`；
- active version：`rules-20260710-192027-d5fbb1`；
- runtime revision：15；
- 45/45 隔离质量门禁通过；
- 从 PostgreSQL 读取 active version/runtime 后独立验签通过；
- production 重启后 `/health` 为 `ok`，40 条规则 ready；
- 后端 329 passed、前端 61 passed、离线评估 50/50、smoke 250/250。

密钥文件位于 gitignored 的 `data/secrets/`，私钥 ACL 仅授予当前服务用户和 SYSTEM。

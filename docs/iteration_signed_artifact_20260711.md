# 生产签名规则迭代：违约金规则 Artifact

状态：已晋级并切换 production

## 目标

在不修改 `app/agent.py` 合同审查核心流程的前提下，将现有 unsigned 活跃规则迁移为
文件化 Ed25519 签名 artifact，并验证 maker-checker、质量门禁、事务晋级和生产启动链路。

## 密钥与配置

- 算法：Ed25519
- key id：`rules-prod-2026-07`
- 私钥格式：PKCS#8 PEM
- 公钥格式：SubjectPublicKeyInfo PEM
- 路径：gitignored `data/secrets/`
- 私钥 ACL：仅当前服务用户和 SYSTEM
- Base64 密钥配置：未启用

文档不记录私钥、公钥正文或本地 API Key。

## Maker-checker 迭代

- 规则：`R-PATTERN-PENALTY-RATE-TOTAL`
- maker：`contract-maker-1`
- checker：`evaluation-checker-1`
- 候选：`cand-57e8010b16`
- iteration：`iter-aa401743bd7d`
- 模式：`manual`
- 基线 version：`rules-20260710-184636-4d4c26`
- 基线 revision：14
- 目标 signed version：`rules-20260710-192027-d5fbb1`
- 生产 runtime revision：15

maker 从已确认的违约金合同反馈生成候选，checker 使用独立账号审批；提议者与审批者不同，
未绕过 maker-checker 约束。

## 质量与签名结果

- 隔离门禁：45/45 通过
- 基线与候选 recall：100%
- 漏报、违规、意外命中和失败增量：均为 0
- 评估数据集摘要：`0b650343fbcf12a1728f8e8d06d7faab2a18809af90a879a68a855dabf5a95fe`
- 评估 artifact 摘要：`658e707c948207cdf3d6bd07be6e32e91ad1ecbb8770e09c5cc5b1a3a9047ebe`
- snapshot 摘要：`ba6b205fabd663a91282136fed308789328db121fb95442c348c441378be5105`
- manifest 摘要：`c210abdb89212b8062ceb98a0493b4e5f1386a00de144fad837e2893c012d2e3`
- artifact 状态：`signed`
- 签名长度：64 bytes

晋级后从 PostgreSQL 分别读取 active runtime 和 version payload，并调用独立验签入口验证
manifest、snapshot、key id 与 Ed25519 signature，结果通过。

## 生产与回归

- `APP_ENVIRONMENT=production`
- PostgreSQL persistent store healthy
- `/health`：`ok`
- 40 条规则 ready
- 后端：329 passed，57 skipped
- 前端：61 passed
- 前端生产 build：通过
- 企业离线评估：50/50，micro/macro precision 与 recall 均为 100%
- smoke：250/250，P95 10.6 ms

全量测试最初发现 pytest 被本机 production `.env` 污染。已新增测试环境隔离规格，并在
`tests/conftest.py` 首次导入应用配置前固定 development、清空本机凭证和签名配置；修复后
全量通过，运行中的 production API 不受影响。

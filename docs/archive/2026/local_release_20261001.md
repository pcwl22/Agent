# 本机发布候选运行手册

状态：`0.2.0-rc.local.20261001` 已部署，正式 0.2.0 质量发布仍被门禁阻断。
本机入口：http://127.0.0.1:18083 。前端 Nginx 将 `/api` 转发至后端。
部署项目为 `agent-local-rc`，与此前的测试库和原 `.env` 分开。

## 登录与配置

管理员账号：`local-admin`。密码保存在本机
`E:\Agent\data\secrets\local-rc-20261001\users\local-admin.password.txt`。
标注和复核流程账号分别为 `contract-maker-1`、`evaluation-checker-1`，对应密码在同目录。
这些是应用角色账号，不能替代实际真人身份、独立复核记录或数据授权。

配置：`data/secrets/local-rc-20261001/compose.env`。会话密钥及 Ed25519 密钥同目录。
该目录已限制为当前 Windows 用户和 SYSTEM 访问，并被 Git 忽略。
不要将配置、密码或私钥上传到仓库。`prepare_local_release.py` 遇到已有配置会保留凭证。
PostgreSQL 和 Redis 密码独立生成；原 `.env` 中的凭证没有修改。

该候选采用 production 鉴权、安全 Cookie、签名规则、受限数据库角色和异步 worker。
40 条规则的签名基线已初始化。LLM、RAG、OCR 关闭，租户外发策略为 deny。
真实模型认证失败已按用户要求暂缓，不会在当前部署中重试。
只监听回环地址；本机部署尚未提供局域网入口或域名 HTTPS。

## 启动、停止与持久化

在 `E:\Agent` 使用 PowerShell 7：

```powershell
docker compose --env-file data/secrets/local-rc-20261001/compose.env `
  -p agent-local-rc -f docker-compose.yml -f deploy/compose.local.yml `
  up -d --no-build backend worker frontend
```

```powershell
docker compose --env-file data/secrets/local-rc-20261001/compose.env `
  -p agent-local-rc -f docker-compose.yml -f deploy/compose.local.yml stop
```

`up` 会先运行 owner 迁移和幂等签名基线检查。不要使用 `down -v`，它会删除持久卷。
数据库卷为 `agent-local-rc_contract_agent_pgdata`，合同/报告/任务载荷卷为
`agent-local-rc_contract_agent_data`。Redis 也使用该项目独立配置和持久卷。
端口：前端 18083、后端 18082、PostgreSQL 15440，均绑定 `127.0.0.1`。

## 镜像与迁移

当前后端镜像：`contract-agent-backend:local-rc-20261001`，不可变镜像标识：
`sha256:1847dafaf72d80e2fd0465b36d092da57a36d1e2e2cace026dca789eac15b776`。
该标识对应本机已验证的镜像索引，记录不依赖可变标签。

数据库版本：`20261001_0019`。新增专用 `contract_checkpoints` schema，建表由迁移账号完成；
运行角色只有表读写和 schema USAGE 权限，没有 CREATE 权限。
checkpoint 的 thread id 为 `tenant_id:task_id`，三张数据表强制启用租户 RLS。
checkpointer 不再尝试自行建表，并校验锁定依赖对应的 checkpoint 迁移版本。

旧 `public` checkpoint 表和旧 thread id 不自动迁移或复用，原数据保留。
升级前应暂停 worker、等待活跃任务结束并备份；旧中断任务若重试，将从保留的原始载荷重新审查。
本机首次生产模式验收曾因旧 worker 自行建表而失败，诊断日志保留；修复后的验收已通过。

已经演练回退至 `contract-agent-backend:local-rc-rollback` 后再恢复当前镜像，数据、会话、报告和导出保留。
回退镜像是在当前修复镜像上恢复旧初始化 CLI 的对照候选，含相同依赖补丁和 schema 0019 支持。
这证明两个兼容候选之间的镜像切换，不能证明回退到 v0.1.x 或跨 schema 降级可用。
迁移降级会删除 checkpoint schema，不应将其作为应用镜像回退操作。

## 备份与恢复

已完成的静默备份位于 `backups/acceptance-20261001/local-rc-0019/`：
数据库 custom dump、SHA-256 元数据、合同/报告文件 ZIP、逐表和逐文件哈希清单。
数据库包括 `public` 和 `contract_checkpoints`，保留运行角色 ACL。
恢复目标是新建的 `contract_agent_restore_localrc_20261001`；主库没有被覆盖。
恢复时使用原集群角色和单独复制的文件，使用受限登录验证报告和三种导出。
这些备份含合成验收数据；开始录入真实资料后，应按实际数据用途配置加密和留存。

以后静默备份时先停止 backend/worker，再执行：

```powershell
pwsh -NoProfile -File scripts/backup_postgres.ps1 `
  -ContainerName agent-local-rc-postgres `
  -OutputDirectory backups/local-rc
```

同时保存数据卷里的 `contracts` 和 `reports`，后者包含尚未完成任务的载荷。
恢复步骤见 [数据库恢复手册](../../backup_restore.md)。跨集群恢复还需独立管理角色、会话密钥、
规则验证公钥及签名私钥；数据库 dump 不备份集群角色或这些密钥。

## 发布剩余条件

真人完整标注、合格独立 holdout 均为 0，数据授权声明尚未提供。
本次正式模式评估实际退出 2：缺少私有 holdout。没有降低门禁，也没有用公开数据替代。
仓库查询未发现 `PRIVATE_HOLDOUT_B64` Secret。修复提交已获授权推送，候选审查为
[草稿 PR #29](https://github.com/pcwl22/Agent/pull/29)。对应远端 CI 结果记录在
`work/acceptance-20261001/release-readiness.json`；基线 CI 成功不能替代候选检查。
独立数据和授权到位后，按 [私有 holdout 手册](../../private_holdout.md) 完成 validate 和受治理门禁，
并固定修复提交、核对对应 CI，再作正式发布决定。
LLM/RAG/OCR 的真实质量和性能仍需独立验证；本机规则候选验收不涵盖这些能力。

完整测试、限制和证据见 [验收记录](acceptance_20261001.md)。

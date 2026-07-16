# 测试环境隔离规格

状态：已实现

## 问题

项目根目录 `.env` 同时承担本地部署配置。部署切换为 production 并启用规则 artifact
签名后，pytest 若直接加载该文件，会污染依赖开发默认行为的单元与 API 测试：未携带凭证的
请求会提前返回 503，测试内生成的 artifact 会从 unsigned 变为 signed。

## 契约

1. pytest 在首次导入 `app.config` 前，必须把 `APP_ENVIRONMENT` 固定为
   `development`。
2. pytest 默认清空企业凭证和全部规则签名配置；需要验证生产鉴权或签名的测试必须通过
   `Settings(...)`、fixture 或 monkeypatch 显式声明配置。
3. 测试隔离不得修改磁盘 `.env`，不得影响已经运行的生产 API 进程。
4. PostgreSQL 集成测试仍由 `TEST_DATABASE_URL` 显式启用，不因本地部署数据库自动运行。
5. 当 `TEST_DATABASE_URL` 指向 `.env` 中的部署数据库时，pytest 必须在收集阶段 fail closed；集成测试只能使用显式创建并在结束后删除的隔离数据库。

## 验收

- 本地 `.env` 为 production 且配置 Ed25519 文件密钥时，全量 pytest 结果与开发机器无关。
- 开发默认鉴权测试保持无凭证可访问。
- unsigned/signed artifact 测试只受各自测试显式配置控制。

# 部署边界加固规格

## 目标

统一开发、测试、Docker 和文档中的后端端口契约，并确保生产异步任务、数据库权限和运行参数不会因隐式默认值降低可靠性。

## 端口契约

- FastAPI 容器内端口固定为 `18080`。
- Docker 宿主机端口由 `BACKEND_HOST_PORT` 控制，默认 `18081`。
- Vite 开发代理默认连接 `http://127.0.0.1:18081`，可用 `VITE_BACKEND_PROXY_TARGET` 覆盖。
- 测试和文档必须引用同一默认值，不允许分别硬编码不同宿主端口。

## 后台任务

- `JOB_RUN_INLINE` 默认必须为 `false`。
- Compose 默认启动独立 worker，不依赖可选 profile。
- 生产环境不得启用进程内任务执行；待重试任务必须由持久化队列和 worker 恢复。

## 配置完整性

`.env.example` 中影响运行行为的缓存、上传、日志、LLM 重试和任务退避参数必须显式转发到 backend 与 worker。

上传处理必须同时限制压缩文件字节、DOCX 条目/解压比例、PDF 页数、抽取字符数和条款数。规则引擎仍审查全部合格内容；外部 LLM 调用受 `LLM_MAX_REVIEW_CLAUSES` 限制，达到预算时报告必须标记降级并记录未送审数量。

## 数据库权限

- `migrate` 一次性服务使用数据库 owner 执行 Alembic，并初始化受限登录账号。
- API 和 worker 不接收 owner URL，只从共享 secret 文件构造 runtime URL。
- runtime 登录账号只能 `SET ROLE contract_agent_runtime`，不得拥有超级用户、DDL、建库、建角色或 `BYPASSRLS` 权限。
- runtime 密码首次启动时随机生成并保存在 `contract_agent_data` volume，后续启动保持稳定。

## 验收

1. 安全配置回归测试验证端口、worker 和环境变量契约。
2. `docker compose config` 可正常展开。
3. 后端单元测试、前端测试和生产构建通过。

后端镜像使用固定 UID 的非 root 用户运行；Nginx 前端使用 `nginx` 用户并监听容器内非特权端口 `8080`。CI 通过 Ruff 的语法、未定义名称和高置信度 Pyflakes 规则阻止明显缺陷进入主分支。

## 评估信号

离线评估必须将 `verified_complete_precision` 与 `partial_unexpected_rate` 分开展示。`partial` 样本的额外命中只能进入人工复核队列，不能借总体 precision 命名暗示为已验证的真实精度。

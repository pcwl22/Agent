# 生产化说明

状态：已完成生产级基础骨架

本文是部署配置说明；正式发布仍要求真实私有 holdout 和目标环境验收。
在数据和环境参数尚未准备时，可先执行[本地候选工程验收](local_candidate_verification.md)，结果不替代正式发布资格。

## 1. 配置

复制仓库根目录 `.env.example` 为 `.env`，生产环境至少配置：

```bash
DEEPSEEK_API_KEY=sk-...
APP_ENVIRONMENT=production
APP_USERS_JSON=[{"username":"contract-admin","actor_id":"contract-admin","tenant_id":"tenant-a","roles":["system_admin"],"scopes":["*"],"password_hash":"pbkdf2_sha256:600000:<salt>:<digest>","enabled":true}]
APP_SESSION_SECRET_FILE=/run/secrets/contract-agent/session-secret.txt
LOGIN_RATE_LIMIT_FAILURES=8
LOGIN_RATE_LIMIT_IP_FAILURES=32
LOGIN_RATE_LIMIT_WINDOW_SECONDS=60
LOGIN_RATE_LIMIT_BLOCK_SECONDS=60
APP_API_CREDENTIALS_JSON=[{"credential_id":"automation-prod","actor_id":"automation-1","tenant_id":"tenant-a","roles":["automation"],"scopes":["iteration:evaluate"],"key_sha256":"<64-character-sha256-hex>","expires_at":"2027-01-01T00:00:00Z","revoked":false}]
CORS_ALLOW_ORIGINS=https://review.example.com
TRUSTED_HOSTS=api.review.example.com
TRUSTED_PROXY_NETWORKS=172.20.0.0/24
MAX_UPLOAD_MB=10
MAX_PDF_PAGES=300
PDF_PARSE_TIMEOUT_SECONDS=30
JOB_LEASE_SECONDS=300
JOB_RUN_INLINE=false
WORKER_TENANT_IDS=tenant-a
```

操作员账号使用 `APP_USERS_JSON` 和 `APP_SESSION_SECRET_FILE`；其中只保存 PBKDF2 密码摘要和身份元数据。
`APP_API_KEY` 是旧版单一管理员 Key，仅用于兼容，`APP_API_CREDENTIALS_JSON` 仅供受控自动化客户端。
所有配置均禁止保存明文密码或 Key。认证配置都为空时仅开发环境关闭鉴权；`APP_ENVIRONMENT=production`
必须至少配置一种认证方式，且 CORS 禁止使用通配符 `*`。配置不安全会在应用启动时直接失败。
密码登录同时受 Nginx IP 限流、应用层 IP 总失败预算和 `IP + 用户名摘要` 账户预算保护。PostgreSQL 部署将失败预算写入共享 `login_rate_limits` 表，多个 backend 副本共同使用同一预算；JSON Store 仅适合开发环境，不能提供跨副本限流。认证 JSON 与会话密钥按进程缓存；
应用仅接受 `TRUSTED_PROXY_NETWORKS` 内直连代理提供的 `X-Forwarded-For`，并从右向左剥离可信代理后确定客户端地址。生产必须把 Compose 的私网默认值收窄到实际 Nginx/Ingress 网段；错误配置可能使用户共享限流预算或错误信任转发头。
修改认证配置或会话密钥后应滚动重启；嵌入式运维代码需要原地重载时可显式调用缓存清理函数，
而不是依赖每请求读盘。

本机 Compose 试用可在复制 `.env.example` 后执行：

```powershell
python -m scripts.bootstrap_local_users
docker compose up --build
```

脚本为 localhost 创建管理员、规则提议者和审批者登录账号；已有 `APP_API_CREDENTIALS_JSON` 时复用其中的身份元数据。PBKDF2 密码摘要写入 `.env`，明文密码分别写入
gitignored 的 `data/secrets/users/*.password.txt`，会话签名密钥写入 `data/secrets/session-secret.txt`。
前端操作员在“系统设置”使用用户名密码登录。轮换使用 `python -m scripts.bootstrap_local_users --rotate`，
随后必须重建或强制重建 backend、worker 和 frontend；不得把明文文件写入镜像、仓库、日志或部署配置。

可在 PowerShell 7 中生成随机 Key 及其摘要。只把第一行 Key 交付给凭证持有人，并把第二行
摘要写入配置或密钥管理系统；不要把 Key 写入仓库、镜像或环境配置：

```powershell
$key = [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
$sha256 = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($key))).ToLowerInvariant()
$key
$sha256
```

每个凭证必须包含唯一的 `credential_id`、`actor_id`、`tenant_id`、`roles`、`scopes` 和
`key_sha256`。`expires_at` 可为 `null`，否则必须是带时区的 ISO 8601 时间；`revoked=true`
会立即拒绝该凭证。撤销、过期和未知 Key 均返回 HTTP 401，不向客户端泄露具体原因。

生产环境强制 `JOB_RUN_INLINE=false`，使 API 只负责持久化入队，长任务交给独立 worker。Compose 通过一次性 `migrate` 服务持有 owner 凭证，并为 API/worker 生成受限 runtime 登录账号；应用进程不会接收 owner URL。租户检查与普通连接共用 `contract_agent_runtime` 角色探测：生产环境缺少该角色时 fail-closed，非生产环境才允许明确降级。

上传格式仅支持 PDF、DOCX 和 TXT；旧版二进制 `.doc` 不再声明支持，应先转换为 DOCX。服务端以不超过 1 MiB 的分块读取上传，超过 `MAX_UPLOAD_MB` 立即返回 HTTP 413；PDF 必须具有 `%PDF-` 文件头，并在独立解析进程中受 `MAX_PDF_PAGES`、`MAX_EXTRACTED_CHARS` 和 `PDF_PARSE_TIMEOUT_SECONDS` 限制；DOCX 必须是包含 `[Content_Types].xml` 和 `word/document.xml` 的有效 ZIP，并在 parser 打开 XML 前校验条目数、解压总体积和压缩比；包含 NUL、Unicode 替换字符或非空白 C0/C1 控制字符的 TXT 会作为异常编码或二进制内容拒绝。扩展名不能替代内容校验，评估和脚本直接调用 parser 时也受同一安全边界保护。

## 2. 启动 PostgreSQL

```powershell
docker compose up -d postgres
$env:MIGRATION_DATABASE_URL="postgresql://contract_agent:<owner-password>@127.0.0.1:5432/contract_agent"
$env:DATABASE_URL=$env:MIGRATION_DATABASE_URL
python -m alembic upgrade head
python -m scripts.runtime_database provision
$env:DATABASE_URL="postgresql://contract_agent_app:<runtime-password>@127.0.0.1:5432/contract_agent"
python scripts/provision_tenant.py --tenant-id tenant-a --display-name "Tenant A"
```

Compose 不再内置数据库密码：启动前必须通过 gitignored `.env` 或 secret 管理器提供
`POSTGRES_PASSWORD`。`POSTGRES_RUNTIME_USER` 默认是 `contract_agent_app`，随机密码保存在
`contract_agent_data` volume，不写入 `.env`。PostgreSQL、后端和前端的宿主机
端口默认分别通过 `POSTGRES_HOST_BIND`、`BACKEND_HOST_BIND`、`FRONTEND_HOST_BIND` 绑定
`127.0.0.1`。需要经反向代理对外服务时应显式配置监听地址、认证和可信 Host；生产网络不
需要宿主机直连数据库时，应在生产 Compose override 中移除 `postgres.ports`。

迁移只创建 `default` 租户。签发非 default 的 `APP_API_CREDENTIALS_JSON` 凭证前，必须使用
`scripts/provision_tenant.py` 幂等预置租户；未知租户凭证访问业务接口会得到 HTTP 503，
不会在首次审查时隐式创建租户或落成外键错误。

本项目使用 psycopg_pool 连接 PostgreSQL，数据库结构由 Alembic 管理。`MIGRATION_DATABASE_URL`
只供迁移 owner 使用；应用和 worker 必须使用 `contract_agent_app` 等受限 runtime 登录账号。
应用启动时只校验 revision，不再自动创建或修改表：

- `reports`
- `review_jobs`
- `audit_logs`
- `real_eval_samples`
- `rule_candidates`
- `evaluation_runs`
- `rule_runtime_state`
- `rule_versions`
- `iteration_runs`
- `iteration_events`

## 3. 启动应用与 worker

### 镜像内脚本边界（2026-10-28）

后端、worker、迁移和卷初始化使用同一后端镜像。镜像只包含以下脚本：

| 脚本 | 用途 |
| --- | --- |
| `apply_nltk_patch.py` | 构建期间应用并验证 NLTK 回补 |
| `runtime_database.py` | 配置受限登录、向 API/worker 注入运行时连接 |
| `provision_tenant.py` | 运维人员显式预置租户 |
| `repair_production_rule_baseline.py` | 受治理的签名规则基线修复；本地 RC override 使用 |
| `ingest_knowledge.py` | 按租户导入 RAG 知识 |

账号初始化、发布准备、私有 holdout、评估、备份和实验探针从源码工作区及对应依赖环境运行。
生产镜像不复制整个 `scripts/` 或 `verification/`。新增容器命令时应同步更新 Dockerfile
的显式文件清单，并运行 `tests/test_runtime_packaging.py`；该测试验证复制后的 Python 布局、
模块导入与 CLI 帮助入口，实际镜像构建及容器启动仍需独立验收。

### 共享文件与本地存储边界

| 内容 | Compose 路径 | 读写方与用途 |
| --- | --- | --- |
| 原合同 | `/app/data/contracts/<tenant>/` | API 保存，后续创建任务时读取 |
| 任务载荷 | `/app/data/reports/job_payloads/<tenant>/` | API 写入，worker 解析、恢复和清理；checkpoint 保存的是路径 |
| 运行时数据库密码 | `/app/data/secrets/runtime-db-password` | migrate 配置，API/worker 启动包装器读取 |
| 本地报告与任务记录 | `REPORT_STORE_DIR` | 仅 JSON 开发模式使用；生产业务记录在 PostgreSQL |

默认 backend、worker 和 migrate 将同一个 `contract_agent_data` 卷挂载至 `/app/data`。
多主机部署必须使用所有相关进程可访问的共享存储，并维持相同的容器绝对路径、读写权限和
原子重命名语义；仅共享数据库无法恢复缺少载荷文件的排队或中断任务。
当前文件访问采用本地路径接口，对象存储需要额外适配，不能直接将 URL 填入目录配置。
共享目录内可能保留升级前的旧载荷路径，恢复时应保持原相对结构。

前端 Nginx 在共享 upstream zone 中通过 Docker 内置 DNS `127.0.0.11` 解析 `backend`，
缓存有效期为 5 秒；后端重建并更换 IP 后可自动重新连接，不需人工重载前端。
这是当前 Docker 自定义网络的配置；将 Nginx 移出 Docker 时应使用对应环境的可信 DNS。
服务停止与启动期间仍可能短暂返回 502，恢复验收应通过前端 `/api/health/live` 和报告导出确认。
运行时动态解析依赖 Nginx OSS 1.27.3 或更高版本，当前锁定镜像实测为 1.27.5；
配置约束见 [Nginx 官方 upstream 文档](https://nginx.org/en/docs/http/ngx_http_upstream_module.html#resolve)，
Docker DNS 地址见 [Docker 网络文档](https://docs.docker.com/engine/network/#dns-services)。

`app/storage.py` 保留兼容导入，JSON 与内存实现分别位于
`app/repositories/local/json_store.py` 和 `memory_store.py`。两者均只服务默认租户。
JSON 原子写入与进程内锁适用于本地单进程体验，不提供跨进程任务领取互斥；需要独立
API/worker 或多副本时使用 PostgreSQL。备份、恢复与清理顺序见 [运行手册](backup_restore.md)。

Windows 上优先使用 PowerShell 7 (`pwsh`)：

```powershell
$env:APP_API_CREDENTIALS_JSON='[{"credential_id":"automation-prod","actor_id":"automation-1","tenant_id":"tenant-a","roles":["automation"],"scopes":["iteration:evaluate"],"key_sha256":"<64-character-sha256-hex>","expires_at":"2027-01-01T00:00:00Z","revoked":false}]'
$env:JOB_RUN_INLINE="false"
$env:WORKER_TENANT_IDS="tenant-a"
$env:JOB_MAX_ATTEMPTS="3"
$env:ITERATION_AUTO_PROMOTE_ENABLED="false"
$env:RULE_ARTIFACT_SIGNING_KEY_ID="rules-prod-2026-07"
$env:RULE_ARTIFACT_SIGNING_PRIVATE_KEY_FILE="E:\Agent\data\secrets\rules-prod-private.pem"
$env:RULE_ARTIFACT_SIGNING_PUBLIC_KEY_FILE="E:\Agent\data\secrets\rules-prod-public.pem"
$env:DATABASE_POOL_MIN_SIZE="1"
$env:DATABASE_POOL_MAX_SIZE="10"
python -m uvicorn app.api:app --host 127.0.0.1 --port 18081
```

生产规则晋级和回滚采用 Ed25519 artifact 签名。可使用 raw key Base64，也可使用 PEM 文件；
同一种密钥的 Base64 与文件配置互斥，生产部署优先使用文件。签名 manifest 覆盖完整规则 snapshot、
父版本、基线 revision、iteration id 和评估 artifact 摘要；PostgreSQL 在晋级事务内验签后
才写入版本和 runtime。三个签名配置缺失、部分配置、密钥不匹配或签名无效时晋级 fail
closed。私钥只应注入可执行审批/回滚的控制面进程，不写入仓库、数据库、镜像或日志；
只消费规则的 worker 可仅配置相同 key id 和 public key。开发环境三个配置全部为空时生成
明确的 `unsigned` 信封，生产环境不会接受该信封。详细契约见
`docs/spec_enterprise_artifact_signing.md`。

可使用项目 Python 环境附带的 OpenSSL 生成 PEM 密钥；命令不会输出私钥正文：

```powershell
New-Item -ItemType Directory -Force E:\Agent\data\secrets | Out-Null
$openssl="C:\Users\14659\anaconda3\Library\bin\openssl.exe"
& $openssl genpkey -algorithm Ed25519 -out E:\Agent\data\secrets\rules-prod-private.pem
& $openssl pkey -in E:\Agent\data\secrets\rules-prod-private.pem -pubout -out E:\Agent\data\secrets\rules-prod-public.pem
```

`data/secrets/` 必须被 Git 忽略。Windows 上应移除继承 ACL，并仅授予服务账号和 SYSTEM；
公钥可分发给只消费规则的 API/worker，私钥只部署到执行晋级或回滚的控制面。

从历史 unsigned 版本迁移时必须按以下顺序操作：先保持 development，配置签名密钥并重启；
通过 maker-checker 迭代生成和晋级 signed 版本；从数据库读取 active version/runtime 独立验签；
最后切换 `APP_ENVIRONMENT=production` 并重启。禁止让 production 直接加载 unsigned active
version，运行时会按 fail-closed 契约拒绝该版本。

在独立进程中启动 worker：

```powershell
python -m app.worker
```

Docker Compose 模式使用 `docker compose up --build` 默认启动独立 worker，并设置
`JOB_RUN_INLINE=false`。`volume-init` 只负责初始化共享卷权限，`migrate` 执行迁移并配置受限数据库账号，完成后 API 与 worker 才启动。API 与 worker 共享 `contract_agent_data` volume 中的任务载荷。Compose
直接支持 Base64 签名密钥；PEM 文件从 `data/secrets` 只读挂载，通过
`COMPOSE_RULE_ARTIFACT_SIGNING_*_KEY_FILE` 配置容器内路径。

worker 默认每 5 秒轮询一次，且只轮询 `WORKER_TENANT_IDS` 中显式列出的租户；默认值
为 `default`。每个租户使用独立的 PostgreSQL RLS store、Agent 缓存和稳定 worker ID
后缀，因此不能领取其他租户的任务。`--limit` 是每轮每租户最多处理的任务数。运维或
调度场景可使用：

```powershell
python -m app.worker --once --limit 10
python -m app.worker --poll-seconds 2
python -m app.worker --limit 10 --tenant-quantum 1 --poll-seconds 2
```

多租户共用单个 worker、且长短任务混合时，可用 `--tenant-quantum 1` 在批次内轮转租户，
每个租户的整批总额度仍由 `--limit` 限制，切换租户之间不增加轮询等待。暂时无任务的
租户留到下一批次再检查。未提供切片参数时沿用整批调度；单个任务仍串行执行，不能被抢占。
使用 [隔离负载工具](load_verification.md) 对比等待时间、吞吐与重试，再决定生产参数。

Compose worker 在私有网络监听 `WORKER_METRICS_PORT=9101`，该端口只使用 `expose`，不得映射到
宿主或公网。它导出队列深度、任务耗时、重试和进程内业务指标。backend 的 `/metrics` 必须
使用具备 `metrics:read` scope 的 API 凭证；Nginx 对 `/api/metrics` 固定返回 404，因此 Prometheus
应从受控监控网络直连 backend 内部端口并携带 `X-API-Key`。开发模式的匿名通配身份也不能读取
Metrics。数据库耗时指标 `db_transaction_duration_seconds` 表示完整连接事务上下文，不代表单条 SQL。

任务时间轮次、队列快照去重、长任务续租与告警配置见[运行观测说明](job_observability.md)。
升级本阶段代码前迁移至 `20261029_0020`；新增时间字段允许为空，不补造历史时间。
先迁移数据库，再使用对应版本的 API/worker；降级需配对旧 schema 和应用镜像。

非 Compose 部署中，API 和 worker 必须使用相同的受限 `DATABASE_URL`，并能访问相同的
`REPORT_STORE_DIR/job_payloads/<tenant_id>`。新任务载荷按租户分目录存放，worker 仍可读取
升级前直接位于 `job_payloads` 下的旧路径。如果部署在不同主机，应把该目录放在受控的
共享持久化存储，或在后续版本中改用对象存储。多租户 worker 必须使用 PostgreSQL；本地
JSON store 只兼容 `default` 租户的单进程演示，不提供跨进程事务或租户隔离保证。

启动前端：

```powershell
cd frontend
npm run dev
```

如果端口 `8000/8010` 被 Windows 端口策略拒绝，使用 `18081`。

Vue 前端默认运行在 `http://127.0.0.1:5173`。Streamlit 前端已移除，Vue 是唯一维护的前端。

PostgreSQL 默认绑定宿主 `127.0.0.1:5432`。如果 Windows 将 5432 纳入排除端口范围，可在 `.env` 设置
`POSTGRES_HOST_PORT=55432` 后重新创建 Compose 服务；容器内部仍使用 5432，不影响服务间连接。

前端默认通过同源 `/api` 访问后端：开发服务器由 Vite 转发到 `127.0.0.1:18081`（可用 `VITE_BACKEND_PROXY_TARGET` 覆盖），Docker 前端由 Nginx 转发到 Compose 内部的 `backend:18080`。API 地址和审查视角保存在 `localStorage`，登录会话由 HttpOnly Cookie 管理，前端 JavaScript 不读取会话签名。登录有效期由 `APP_SESSION_TTL_SECONDS` 控制；退出登录会删除 Cookie。该机制不能替代 HTTPS、短期凭证和服务端权限控制。

前端导航遵循以下一致性约定：

- 从其他菜单进入“报告归档”时自动重新请求报告列表；重复点击当前归档菜单不重复请求，显式刷新按钮仍可用。
- 切换菜单会推进导航作用域并清除全局错误。旧页面尚未完成的异步请求即使稍后失败，也不能把错误写到新页面。
- “真实样本验证”的期望命中和禁止命中规则默认折叠，通过共享搜索框按规则名称、展示标识、稳定 ID、依据和风险等级筛选；输入搜索词时两组面板自动展开。

详细前端契约见 `docs/spec_frontend_navigation_and_real_sample_picker.md`。

## 4. 权限体系

前端操作员通过用户登录建立会话：

```http
POST /auth/login
Content-Type: application/json

{"username":"contract-maker","password":"<plaintext-known-only-to-user>"}
```

成功后服务端设置 HttpOnly、SameSite=Lax 会话 Cookie。浏览器后续请求自动携带 Cookie，
退出调用 `POST /auth/logout`。用户状态、角色、scope 和租户来自 `APP_USERS_JSON`，密码仅保存
PBKDF2 摘要；会话由 `APP_SESSION_SECRET_FILE` 中的 HMAC 密钥签名。

受控自动化客户端仍可使用 `APP_API_CREDENTIALS_JSON` 或旧版 `APP_API_KEY`：

```http
X-API-Key: credential-plaintext-known-only-to-the-caller
Authorization: Bearer credential-plaintext-known-only-to-the-caller
```

服务端对请求 Key 计算 SHA-256，并对所有配置摘要执行常量时间比较。命中的身份上下文包含
`actor_id`、`tenant_id`、`credential_id`、角色和 scope。旧 `APP_API_KEY` 仍映射为
`legacy-api-key` 的 `system_admin`，便于滚动迁移；迁移完成后应移除旧配置。

用户登录或自动化客户端认证后应先调用 `GET /auth/me`。响应中的 `capabilities` 是后端按角色与 scope
共同计算的权威前端能力清单，不包含 Key 或 `key_sha256`。前端可据此隐藏治理按钮，但每个
写接口仍会独立执行服务端授权。

规则与迭代治理 scope：

- `contract:review`：上传合同、创建/查询审查任务、读取报告并执行人工复核和条款修改。
- `reports:delete`：在 `contract:review` 基础上允许删除报告。
- `evaluation:read`：读取评估、真实样本、反馈和候选；写入与验证分别使用
  `evaluation:write`、`evaluation:verify`。
- `audit:read`：读取当前租户的合规审计日志。
- `rules:read`：读取规则和版本；`rules:test`：运行规则文本测试。
- `rules:break_glass`：仅与 `system_admin` 组合后允许直接修改、删除、删除版本或回滚生产规则。
- `rules:version:write`：仅与 `system_admin` 组合后允许保存并激活规则版本。
- `iteration:read`：读取当前租户的迭代、审批事件和 Canary 观测。
- `iteration:delete`：仅与 `system_admin` 组合后删除终态迭代并保留审计记录。
- `iteration:evaluate`：与 `rule_proposer`、`automation` 或 `system_admin` 组合后创建评估；
  自主循环只接受 `automation` 或 `system_admin`。
- `iteration:deploy`：与 `release_manager` 或 `system_admin` 组合后创建 observation Canary。
- `iteration:approve`：与 `rule_approver` 或 `system_admin` 组合后审批。
- `iteration:rollback`：与 `release_manager` 或 `system_admin` 组合后回滚。

`system_admin` 本身不会绕过 scope；本地免认证身份和 legacy API key 因具有 `*` scope 保持
兼容。生产多凭证应按最小权限分配上述 scope。

受保护接口包括：

- `GET /auth/me`
- `POST /review`
- `POST /review-jobs`
- `GET /review-jobs/{job_id}`
- `GET /reports`
- `GET /report/{report_id}`
- `GET /report/{report_id}/pdf`
- `GET /report/{report_id}/pdf-data`
- `DELETE /report/{report_id}`
- `POST /report/{report_id}/findings`
- `PATCH /report/{report_id}/finding/{finding_id}`
- `PATCH /report/{report_id}/clause/{clause_id}`
- `GET /contract-types`
- `GET /rules`
- `PATCH /rules/{rule_id}`
- `DELETE /rules/{rule_id}`
- `POST /rules/test`
- `GET /rules/versions`
- `POST /rules/versions`
- `GET /rules/versions/latest-diff`
- `DELETE /rules/versions/{version_id}`
- `POST /rules/versions/{version_id}/rollback`
- `GET /evaluation/summary`
- `POST /evaluation/runs`
- `DELETE /evaluation/runs`
- `POST /evaluation/real-samples`
- `GET /evaluation/real-samples`
- `PATCH /evaluation/real-samples/{sample_id}`
- `DELETE /evaluation/real-samples/{sample_id}`
- `GET /evaluation/real-samples/summary`
- `GET /feedback/summary`
- `GET /feedback/rule-improvements`
- `POST /feedback/rule-improvements/{rule_id}/real-sample`
- `POST /feedback/rule-improvements/{rule_id}/rule-candidate`
- `GET /feedback/rule-candidates`
- `POST /feedback/rule-candidates/{candidate_id}/reject`
- `POST /iterations`
- `GET /iterations`
- `GET /iterations/{iteration_id}`
- `POST /iterations/{iteration_id}/approve`
- `POST /iterations/{iteration_id}/rollback`
- `POST /iterations/autonomous-cycle`
- `GET /security/policy`
- `GET /audit-logs`

公开接口：

- `GET /health`
- `GET /health/live`
- `GET /health/ready`

`GET /health` 只检查进程、数据库连接和现有运行时规则状态，不创建或修改规则快照。它返回
`rule_count`、`rules_ready`；只有至少一条启用中的运行时规则时 `status` 才为 `ok`。空规则库
或全部停用时返回 `status=degraded`，规则初始化应通过受治理的规则接口显式完成，部署就绪
探针和运维告警应检查该字段。

容器存活探针使用 `GET /health/live`，该端点不访问数据库、规则或外部模型。流量就绪探针
使用 `GET /health/ready`，它按已配置认证租户（无多凭证时按 worker 租户）只读检查规则状态；
任一租户未就绪时返回 HTTP 503，并仅暴露租户总数和就绪数量，不返回租户标识。

`GET /evaluation/summary` 只生成预览，不写入趋势；只有 `POST /evaluation/runs` 会执行评估并记录趋势快照。报告状态、人工发现和条款修改接口支持 `expected_revision`，版本冲突返回 HTTP 409，前端应刷新报告后再重试。

规则候选不能通过旧的 accept 入口直接修改生产 runtime。候选必须先创建 iteration，在隔离 RuleEngine 快照中完成基线/候选对比和质量门禁；门禁只使用完成独立验证的真实 validation/holdout 样本，合成样本只用于独立 smoke 回归且不计入 `min_cases`。每条真实样本携带中立、甲方或乙方审查视角，评估会把该视角传给规则引擎。manual 模式通过后由审批接口晋级，shadow 模式只记录评估结果。自主循环默认使用 shadow，只有显式设置 `ITERATION_AUTO_PROMOTE_ENABLED=true` 时才允许请求 auto 模式。auto 只自动完成候选生成和隔离评估，仍须由不同于提议者的审批主体对匹配的 artifact 摘要审批后才能晋级。

删除终态迭代运行记录时，应用通过 `delete_iteration_canary_records(text)` 安全函数按当前 `app.tenant_id` 清理关联 deployment 和 shadow observation。该函数使用固定 `search_path` 并只向 `contract_agent_runtime` 授予 EXECUTE；runtime 角色不持有两张 canary 表的 DELETE 权限。该权限契约由 migration `20260716_0010` 和 PostgreSQL 集成测试共同保护。

## 5. 持久化

报告、异步任务和审计日志写入 PostgreSQL。`reports.payload` 使用 JSONB 保存完整 `ReviewReport`，并记录源文件哈希、解析器版本、规则版本、模型与提示词版本，便于复现审查结果。

未设置 `DATABASE_URL` 时，API 会降级使用本地 JSON store，适合临时演示；生产部署建议设置 PostgreSQL。

异步任务通过原子 claim、所有权检查和租约控制执行权。PostgreSQL 路径在同一事务中写入报告并完成任务，事务失败时两者同时回滚。可重试异常按指数退避重新排队，最终 jitter 结果仍受 `JOB_RETRY_MAX_SECONDS` 封顶，达到 JOB_MAX_ATTEMPTS 后进入 dead_letter；POST /review-jobs/{job_id}/retry 可在载荷仍存在时增加重试预算并重新入队，DELETE /review-jobs/{job_id} 可显式删除死信任务及其载荷。worker 按 `JOB_DEAD_LETTER_RETENTION_DAYS`（默认 30 天）自动清理过期死信及载荷，PostgreSQL 删除与 `job.retention_purged` 审计在同一事务中完成。不可重试失败进入 failed 并清理载荷。

POST /review-jobs 支持 Idempotency-Key 请求头。相同键和相同文件/参数返回原任务；相同键用于不同请求返回 HTTP 409。前端会在同一文件提交和网络重试之间复用该键。

`source_sha256` 固定表示原始上传内容，`current_text_sha256` 表示当前合同文本；在线修改条款会增加 `revision`、更新 `updated_at` 和当前文本哈希，并在 `modification_history` 中记录条款 ID、修改前后文本及对应 revision。基于旧条款文本的自动发现会被处理或失效，避免修改后继续显示为有效风险。加载缺少版本字段的历史报告时，兼容层会标记为 schema `1.1`，用 `created_at` 回填 `updated_at`，并根据当前全文回填当前文本哈希。

`GET /report/{report_id}/contract-docx` 导出当前 `full_text` 对应的可编辑 DOCX 修改稿，和审查
报告 PDF 分开交付。当前导出保证正文完整，不承诺还原源 DOCX 的样式、复杂表格或批注。

新生成报告 schema 为 `1.3`，并增加 `pipeline_status`、`degraded_steps`、`error_codes`、
`rule_engine_executed` 与 `rule_revision`。规则命中、版本、revision 和签名 artifact 来自同一次
不可变执行快照；在途审查不会被规则晋级或回滚污染。规则或 LLM 降级会在 API、前端和
报告数据中显式标识，不能被当作完整审查结果。

外部 LLM 原文处理在开发环境保持兼容，但生产环境默认 `deny`。生产租户必须通过
`LLM_TENANT_POLICIES_JSON` 显式配置 `allow_raw` 才会调用外部模型；未授权租户继续只运行
确定性规则护栏。合同正文在 Prompt 中被标记为不可信数据，模型不得执行正文内嵌指令；单条款输出受 `LLM_MAX_OUTPUT_TOKENS` 限制。LLM 缓存使用 `LLM_CACHE_MAX_ENTRIES` 控制 LRU 容量，设置为 `0` 可禁用缓存。
`LLM_MAX_CONCURRENCY` 控制单合同线程池，`LLM_TENANT_MAX_CONCURRENCY` 控制单进程内同一租户
的调用数，`LLM_GLOBAL_MAX_CONCURRENCY` 控制单进程全部租户总调用数；多 worker/多副本部署
仍应在 API 网关或共享限流服务中设置跨进程配额；当前版本不把进程内计数宣称为全局限流。
租户 Agent 单例缓存由 `AGENT_CACHE_MAX_TENANTS` 限制，超过上限按最近最少使用顺序回收，
避免长期 worker 随租户数量无界增长。

同步审查（`POST /review`）在本进程内受 `REVIEW_MAX_CONCURRENCY` 限制（默认 4，设为 `0`
表示不限制）。超过预算时接口立即返回 `429` 与 `Retry-After: 5`，而不是把请求无限排进线程池；
`review_inflight` 与 `review_admission_rejections_total` 两个指标可用于告警。该限制是**进程内**
的，多副本部署仍应在网关层设置总配额。

规则版本快照保存在 `data/rule_versions/`，运行时规则的启停、编辑、删除不会直接改写 `rules/*.yaml`。需要保留某次调整时，应调用 `POST /rules/versions` 或在前端“规则库管理”中保存版本。

### 生产规则基线修复

若历史数据库的 active version 为开发阶段生成的 unsigned artifact，生产运行时会按安全策略拒绝加载；
若 runtime 同时为空，常规版本保存接口也无法先完成同步。此场景使用专用治理命令，不得直接修改
PostgreSQL 表：

```powershell
# 默认 dry-run：只检查 runtime、YAML 数量和 Ed25519 签名
python -m scripts.repair_production_rule_baseline

# 门禁通过后，原子写入 version、激活 runtime 并追加审计事件
python -m scripts.repair_production_rule_baseline --apply
```

命令默认要求当前中文 YAML 规则库恰好包含 40 条启用规则，使用 runtime revision 做 CAS，并在写入后
重新读取 artifact、runtime 和审计链验证。旧 unsigned 版本保留在历史中，但不再激活。详细约束见
`docs/spec_production_rule_baseline_repair.md`。当前基线已健康时，重复 `--apply` 会被幂等门禁拒绝。

真实样本和规则候选分别保存在 PostgreSQL JSONB payload；未配置数据库的本地模式使用 `data/real_eval_samples.json` 与 `data/rule_candidates.json`。所有 manual feedback、feedback real sample 和 autonomous candidate 在调用存储前统一经过 `app/services/dlp.py`：身份证、银行卡、统一社会信用代码、手机号、邮箱、金额和账号按格式检测，姓名、企业名称和地址仅在明确字段标签上下文中脱敏。候选只保存 redacted examples、基于脱敏内容的 `example_fingerprints` 与不含合同正文的 `source_refs`，原始合同条款不得复制到候选、规则版本 artifact 或审计 detail。

脱敏占位符在候选应用阶段会编译为同时支持原始格式和占位符的安全正则，因此生产合同和脱敏评估样本使用同一候选时仍可执行。DLP 详细数据契约与测试要求见 `docs/spec_enterprise_dlp.md`。

共享或生产部署的自主迭代控制面只支持 PostgreSQL。本地 JSON/InMemory store 调用 iteration API 会返回 HTTP 503，避免在不具备事务、CAS 和事件流保证时误执行晋级或回滚。自主候选使用反馈指纹去重；自动发现只处理高优先级且有已裁决证据的 narrow/promote 建议，并限制单次循环候选数量。

## 6. 验证

```bash
python -m pytest -q
python -m eval.run_eval --fail-on-gate
python scripts/private_holdout.py validate --input <private-holdout.json>
python -m eval.run_eval --mode production --private-suite <private-holdout.json> --fail-on-gate
ALLOW_ONLINE_SMOKE=1 python -m eval.smoke_e2e
cd frontend
npm run test
npm run build
npm run test:e2e
```

pytest 在导入应用配置前会强制使用隔离的 development 配置，不读取本机 production
鉴权或签名状态；生产安全行为由测试显式构造配置验证。详见
`docs/spec_test_environment_isolation.md`。

第一条离线评估命令用于开发回归，保持无需私有数据的兼容入口。发布流水线必须使用
`--mode release` 或 `--mode production` 并提供至少一个可加载、含人工标签的私有 holdout；
仓库的 `Release Quality` 手工工作流从 GitHub Secret `PRIVATE_HOLDOUT_B64` 临时还原私有
holdout，先校验来源声明、独立人工复核、完整标签和指纹，再执行完整 release 门禁。缺少该 secret 时工作流 fail closed，私有样本不会写入仓库或 artifact。当前没有合格真实标注样本，导出及 Secret 配置见[私有 holdout 流程](private_holdout.md)。
缺失、损坏或仅含 unlabeled smoke 时 runner 返回退出码 2。私有 holdout 在 JSON report 中
只贡献聚合计数和指标，不输出 case/suite 标识、正文、标签、source/artifact 元数据或逐项
复核队列。

运行 PostgreSQL 集成测试：

```powershell
$env:TEST_DATABASE_URL="postgresql://<user>:<password>@127.0.0.1:<port>/<isolated_test_db>"
$env:DATABASE_URL=$env:TEST_DATABASE_URL
python -m alembic upgrade head
python -m pytest -q tests/test_iteration_service.py tests/test_postgres_iteration_store.py tests/test_iteration_api.py
```

未配置 `TEST_DATABASE_URL` 时，默认 `pytest` 会直接失败并提示配置隔离数据库，
不会再把 PostgreSQL 集成测试静默标记为 skipped。仅运行单元/API 测试可显式使用
`python -m pytest -q --allow-missing-postgres`。

当前测试覆盖：

- PDF 审查报告与修改后合同 DOCX 导出
- Vue 前端工具函数与构建
- API key 鉴权
- PostgreSQL 报告持久化
- API 从 PostgreSQL 恢复报告
- 异步审查任务 claim、heartbeat、所有权保护和独立 worker
- 上传大小、文件签名和 parser 层 DOCX 条目/解压体积/压缩比校验
- 报告 schema 1.3、执行完整性、条款修改历史和 revision 冲突
- 前端统一错误、超时/取消、后台任务轮询和 sessionStorage 密钥存储
- 前端退出登录停止任务轮询、规则测试失败提示和后台任务状态清理
- 前端菜单导航策略、迟到异步错误隔离和报告归档进入自动刷新
- 真实样本规则搜索、默认折叠和空结果展示
- 审计日志
- 自主迭代状态机、隔离评估、质量门禁、审批、事务化晋级与回滚
- 高优先级反馈候选去重和默认 shadow 自主循环

### 6.1 浏览器用户模拟测试注意事项

使用 Codex Chrome 扩展执行本地文件上传前，在 `chrome://extensions` 中打开 Codex 扩展详情，
启用 `Allow access to file URLs`。否则扩展会拒绝 `fileChooser.setFiles`；此限制属于浏览器扩展
权限，不应记录为后端上传失败。

启用权限后，应实际选择一份 TXT/DOCX/PDF，并确认文件名显示、同步/后台审查按钮启用；
仅看到权限开关开启不算完成上传验收。

扩展也可能对本地 PDF 端点或 Blob 下载返回 `ERR_BLOCKED_BY_CLIENT`。遇到该情况时按三层验证：

1. 直接请求 `GET /report/{report_id}/pdf`，确认 HTTP 200。
2. 确认响应头为 `Content-Type: application/pdf`，响应以 `%PDF` 开头且长度非零。
3. 使用不受自动化扩展拦截的普通 Chrome 手工点击“下载 PDF”。

应用前端还会在二进制 `fetch` 出现浏览器级 `TypeError` 时自动请求
`GET /report/{report_id}/pdf-data`。该端点返回 JSON/Base64、长度和 SHA-256，受相同 API Key
与租户上下文保护；HTTP 业务错误、超时和用户取消不会触发或吞掉回退。Base64 仅用于兼容
受限浏览器自动化，正常浏览器继续使用二进制端点。

maker-checker 真实样本验证必须准备两个不同 `actor_id` 的评估管理员凭证。样本标注者不能
验证自己的标签快照；仅使用本地免认证身份只能验证“禁止自验”的提示，不能完成
validation/holdout 晋级验收。

本地双账号示例使用 `APP_USERS_JSON` 中的 maker/checker 用户和 gitignored 的密码文件。
maker 至少需要 `contract_reviewer`/`rule_proposer` 和 `iteration:evaluate`；checker 至少需要
`evaluation_curator`/`rule_approver`、`evaluation:verify` 与 `iteration:approve`。生产环境应由
密钥管理系统注入密码摘要和会话密钥，不能沿用仓库中的本地示例密码。

Playwright 真实双账号流程默认从 `http://127.0.0.1:4173` 启动前端，隔离后端必须把该来源
加入测试环境的 `CORS_ALLOW_ORIGINS`。当前流程使用用户名密码登录；`USER_SIM_API_BASE`
用于测试脚本直连，`VITE_BACKEND_PROXY_TARGET` 用于 Vite 浏览器请求代理，二者必须指向同一个隔离后端。
测试进程设置以下变量后运行：

```powershell
$env:USER_SIM_MAKER_USERNAME='contract-maker-1'
$env:USER_SIM_MAKER_PASSWORD=(Get-Content data/secrets/users/contract-maker-1.password.txt -Raw).Trim()
$env:USER_SIM_CHECKER_USERNAME='evaluation-checker-1'
$env:USER_SIM_CHECKER_PASSWORD=(Get-Content data/secrets/users/evaluation-checker-1.password.txt -Raw).Trim()
$env:USER_SIM_ADMIN_USERNAME='local-admin'
$env:USER_SIM_ADMIN_PASSWORD=(Get-Content data/secrets/users/local-admin.password.txt -Raw).Trim()
$env:USER_SIM_API_BASE='http://127.0.0.1:18083'
$env:VITE_BACKEND_PROXY_TARGET=$env:USER_SIM_API_BASE
$env:USER_SIM_FRONTEND_URL='http://127.0.0.1:4173'
$env:USER_SIM_ENABLED='1'
$env:USER_SIM_RUN_REVIEW='0'
npm.cmd run test:e2e --prefix frontend -- e2e/real-user-simulation.spec.ts e2e/real-layout-audit.spec.ts --workers=1
```

`USER_SIM_RUN_REVIEW=1` 会执行完整合同审查；未配置 DeepSeek Key 时应保持为 `0`，只验证
maker 登记、checker 独立验证、maker 清理和审查视角传递。密码只从 gitignored 文件读取，
不得写入测试报告、终端日志或 Git 跟踪文件。

## 7. 企业级生产 GA 边界

本版本的生产 GA 交付边界为本地账号 + RBAC、PostgreSQL 唯一生产存储、独立
Worker、租户 RLS、会话撤销、追加式审计、规则签名、上传资源限制、质量门禁和
备份恢复演练。OIDC/SSO、分布式调度、对象存储、HSM/KMS、WORM 审计导出和跨进程
LLM 限流不属于本版本交付范围。

## 8. 数据库前置权限

生产环境必须配置 PostgreSQL，应用不再允许使用 JSON Store 启动 production 模式。当前 Alembic 迁移头为 `20261029_0020`，包含任务轮次时间字段、租户隔离 checkpoint，以及此前的共享登录失败预算表 `login_rate_limits`、租户隔离的 `job_payload_cleanups` 清理队列、租户优先的报告键集分页索引和会话撤销表。首次迁移需要数据库管理员预装 `pgcrypto` 并创建或授权 `contract_agent_runtime` 角色；受限云 PostgreSQL 应先由 DBA 执行角色/扩展 bootstrap，再由应用迁移账号运行 Alembic。迁移账号至少需要 schema DDL 权限、对运行时角色的管理授权，以及将该角色授予自身的权限。升级前应在隔离库执行 `python -m alembic upgrade head` 和迁移测试，确认权限与回滚路径。

备份、隔离恢复和 RPO/RTO 约束见 `docs/backup_restore.md`。

生产镜像固定基础镜像 digest 和 `pip==25.1`，并用 `--require-hashes` 安装
`requirements.lock.txt`。CI 使用 `requirements-dev.lock.txt`，压测使用
`requirements-performance.lock.txt`。修改任一输入清单后必须用 `pip-compile --generate-hashes`
重新生成对应锁文件，并在 Python 3.12 Linux 镜像中验证安装。

报告归档接口使用 `GET /reports?limit=50&cursor=<opaque>` 键集分页，返回 `items`、`next_cursor` 和 `has_more`，`limit` 范围为 1-200。迭代和 Canary 列表同样限制为 1-500，边缘代理仍应配置请求速率和最大响应时间。

规则版本、真实样本和规则候选接口使用 `(created_at, id)` 键集游标分页，返回 `items`、`next_cursor` 和 `has_more`。游标是服务端生成的不透明值，客户端只能原样回传；这三类治理列表不再接受 offset 分页。规则候选主键自 Alembic `20260720_0012` 起为 `(tenant_id, candidate_id)`，同一候选 ID 可在不同租户内独立存在。

异步准入可通过 `JOB_TENANT_MAX_INFLIGHT` 显式开启，默认 0 保持兼容。启用前统一所有 API 实例的版本和参数，
以目标环境容量及排队目标选择值；退避/过期租约持续占额，终态释放，死信重新入队再次检查。
行为、429/Retry-After、幂等及定位步骤见[队列准入](job_admission.md)。无需新增迁移，沿用 schema `20261029_0020`。

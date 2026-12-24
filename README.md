# 合同智能审查 Agent

[![CI](https://github.com/pcwl22/Agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/pcwl22/Agent/actions/workflows/ci.yml)
[![Release Quality](https://github.com/pcwl22/Agent/actions/workflows/release-quality.yml/badge.svg?branch=main)](https://github.com/pcwl22/Agent/actions/workflows/release-quality.yml)
[![Latest Release](https://img.shields.io/github/v/release/pcwl22/Agent)](https://github.com/pcwl22/Agent/releases/latest)

面向中文商务合同的本地化、私有化智能审查与规则持续迭代平台。系统接收 PDF、DOCX 或 TXT 合同，完成正文解析、条款切分、合同类型识别、角色化规则检测和可选 LLM 语义审查，并输出可定位、可解释、可复核、可导出的审查报告。

项目当前以 **中文确定性规则库** 为主线，Vue 是唯一前端。CUAD、英文规则库和外部英文合同数据集均已退出运行链路。

求职作品集入口见[简历展示与演示指南](docs/project_showcase.md)：包含简历文案、五分钟演示脚本、已有工程证据和展示完成清单。

## 当前版本

本分支开发版本为 **0.2.0**，完成四个 Agent 的编排、LlamaIndex/Milvus 检索、合同任务界面和报告导出。
最近的稳定发布仍为 [`v0.1.2`](https://github.com/pcwl22/Agent/releases/tag/v0.1.2)。
0.2.0 尚未发布：缺少真实人工标注并独立复核的私有 holdout，正式发布门禁保持关闭。
公开评估及合成合同测试不能替代真实 holdout，准备方式见 [私有 holdout 文档](docs/private_holdout.md)。

版本号由根目录 `VERSION` 提供，API、Docker 默认配置及前端 package 元数据同步更新。

仓库状态（2026-10-28）：验证实验子系统已迁至顶层 `verification/`，使用独立依赖锁与 CI job；持久层已按聚合拆分，规则页面与样式已拆分，视觉回归和覆盖率门槛已接入 CI。当前任务与验收进度见 [分阶段优化执行计划](docs/optimization_execution_20261028.md)；此前的整理与重构记录见 [历史优化计划](docs/optimization_plan_20261026.md)。

## 快速开始

Docker 路线（推荐，自带 PostgreSQL、Redis、Milvus 与后端 worker）：

```powershell
Copy-Item .env.example .env
python -m scripts.bootstrap_local_users
docker compose up --build
```

浏览器打开 `http://127.0.0.1:5173`，在“系统设置”用 `data/secrets/users/` 下的账号登录。
不使用 Docker 的本地开发步骤见[本地开发](#本地开发)，容器细节见 [Docker Compose](#docker-compose)。

## 核心能力

- **中文合同审查**：支持 PDF、DOCX、TXT，校验文件类型、真实签名、DOCX 条目数、解压体积、压缩比和上传大小；解析层与 API 上传层共用安全边界。
- **甲乙方双视角**：中立、甲方、乙方是贯穿审查流水线的输入，不只是 Prompt 开关；角色会影响规则适用性、LLM 上下文、风险评分和整改建议。
- **规则与 LLM 协同**：先运行可解释的中文规则，再按条款并发调用可选 DeepSeek LLM，最后去重、合并并保留来源。
- **可选知识检索**：LlamaIndex + Milvus 按租户检索制度、法规和模板，可附加可核验的依据，并通过独立开关启用依据辅助判断；配置、导入和验证见 [RAG 文档](docs/rag.md)。
- **条款级证据定位**：命中的发现显示在对应原文条款下方，包含问题说明、处理建议、整改建议文本和依据；未定位或人工补充的发现保留在补充发现区。
- **人工审查闭环**：审查人员可确认风险、标记误报、直接修改合同原文，并补充机器未识别的风险。
- **合同与任务**：上传并保存合同，查看最新任务和四个 Agent 的状态、耗时；刷新页面后可从任务链接继续查看。
- **报告与合同导出**：导出 JSON、Markdown、PDF、报告 DOCX，以及独立的合同修改稿 DOCX；报告展示法律依据与随人工处理状态更新的风险关注分。
- **持久化后台任务**：任务支持幂等创建、租约领取、指数退避重试、死信、重新入队和独立 worker；退避 jitter 不会突破最大延迟，过期死信删除与审计原子提交。
- **真实样本治理**：采用 maker-checker 机制登记、修改、复核和删除真实样本，明确期望命中与禁止命中规则。
- **规则迭代治理**：人工反馈可转真实样本或规则候选；候选通过隔离评估、质量门禁、审批、签名、灰度和回滚后才能进入运行规则库。
- **企业安全能力**：支持多租户凭证、哈希密钥、细粒度 scope、PostgreSQL RLS、追加式审计链和前端能力导航。
- **运行可靠性**：租户检查与普通连接复用 runtime 角色探测；规则版本晋级和回滚支持内容校验后的幂等重放；退出登录会停止后台任务轮询。

## 工作流程

```mermaid
flowchart LR
    A["上传合同"] --> B["安全校验与文本解析"]
    B --> C["条款切分与合同类型识别"]
    C --> D["加载中立/甲方/乙方角色画像"]
    D --> E["中文规则检测"]
    D --> F["可选 LLM 并发审查"]
    E --> G["去重、合并与角色化评分"]
    F --> G
    G --> H["人工确认、误报与原文修改"]
    H --> I["PDF/DOCX 导出"]
    H --> J["真实样本与规则候选"]
    J --> K["隔离评估与质量门禁"]
    K --> L["双人审批、签名、灰度与回滚"]
```

报告流水线状态分为 `complete`、`degraded`、`failed` 和 `legacy_unknown`。规则或 LLM 单步异常不会被悄悄忽略，报告会记录降级步骤和执行完整性。HTTP 响应、日志和审计记录共享 `X-Request-ID` 关联值。

## 前端功能

Vue 工作台按登录主体的后端能力动态展示导航：

- 审查工作台：上传合同、选择审查视角、查看条款和发现、复核、修改正文。
- 报告归档：刷新历史报告、继续复核、导出 PDF/DOCX、按权限删除报告。
- 规则库管理：按合同类型查看中文规则，测试、编辑、删除、保存版本、比较差异和回滚。
- 真实样本验证：维护真实片段、期望命中和禁止命中，并由不同人员完成复核。
- 人工反馈沉淀：查看已裁决发现，将反馈转为真实样本或规则候选。
- 规则候选队列：查看候选状态并进入受治理迭代，不允许绕过门禁直接写入生产规则。
- 覆盖矩阵与评估仪表盘：基于当前真实样本和规则运行结果动态计算覆盖、漏报和违规命中。
- 迭代控制台：创建 shadow/manual 迭代，查看质量门禁、审批、灰度和回滚记录。
- 系统设置：配置 API 地址、登录身份，查看连接及安全策略状态。

前端使用用户名密码登录，服务端通过 HttpOnly 会话 Cookie 识别身份。生产 Docker 前端通过 Nginx 将同源 `/api` 代理到后端，避免在构建产物中固化后端地址。

## 技术架构

交付验证可执行 `python -m scripts.verify_delivery`，自动构建独立镜像并验证审查、导出和配套恢复；
使用方式与证据说明见[一键隔离交付验证](docs/delivery_verification.md)。
可选的 BuildKit 缓存、源码/镜像构建凭据及 CI 分工见[构建验证说明](docs/build_verification.md)。
固定候选的长时负载、延迟故障及工程/正式发布边界见[本地候选验收](docs/local_candidate_verification.md)。

多租户负载验证可执行 `python -m scripts.verify_load`，比较长短合同积压、失败重试和租户等待时间；
`--tenant-quantum` 可启用 worker 批次内轮转，测量方式见[隔离负载验证](docs/load_verification.md)。

任务轮次时间、排队与完成指标、worker 状态以及可验证的告警示例见[运行观测说明](docs/job_observability.md)。

异步队列支持可选的租户持久化准入、满额幂等重放与手动重试提示，配置和验收见[队列准入说明](docs/job_admission.md)。

| 层 | 技术与职责 |
| --- | --- |
| 前端 | Vue 3、TypeScript、Vue Router、Vite；负责工作台、治理页面和能力导航 |
| API | FastAPI、Pydantic；负责 HTTP 协议、鉴权、参数校验和依赖注入 |
| 应用服务 | `app/services/`；封装报告、反馈、真实样本、规则和迭代用例 |
| 审查领域 | LangGraph Supervisor 分派 Document、Clause、Risk、Report Agent；沿用规则引擎和角色化审查逻辑 |
| 检索与缓存 | LlamaIndex + Milvus 按租户过滤知识；Redis 缓存执行进度，PostgreSQL 保存任务和 checkpoint |
| 持久化 | PostgreSQL/psycopg、Alembic、仓储层；开发模式可回退到本地 JSON 报告存储 |
| 交付 | Docker、Docker Compose、Nginx、GitHub Actions |

完整执行链路、报告接口、评分定义及部署步骤见 [多 Agent 架构](docs/multi_agent_architecture.md)。

## 项目结构

```text
.
├─ app/                       产品后端（FastAPI）。生产镜像只带 app/、rules/、
│  │                          knowledge/、migrations/、scripts/、security/
│  ├─ api.py                  应用装配、中间件与生命周期
│  ├─ runtime.py              API、worker 与服务共用的资源工厂和租户 Agent 缓存
│  ├─ dependencies.py         HTTP 身份到租户资源的依赖绑定
│  ├─ routers/                13 个路由模块，66 个端点
│  ├─ services/               报告、反馈、真实样本、规则、迭代等应用服务
│  ├─ graph/ agents/          LangGraph Supervisor 图与 Document/Clause/Risk/Report Agent
│  ├─ review/                 文档、条款、风险、报告阶段实现及发现合并、步骤执行
│  ├─ llm/ rag/ tools/        LLM 客户端、按租户检索、文档解析工具
│  ├─ ports/                   持久化端口：无关适配器的异常、Protocol 契约与按聚合的窄视图
│  ├─ repositories/            PostgreSQL 聚合仓储，以及 local/ 下的 JSON/内存适配器
│  └─ *.py                    领域模块：rule_engine、llm_reviewer、parser、
│                             postgres_store（门面）、storage、worker、auth 等
├─ frontend/                  Vue 3 + Vite 工作台（src/、e2e/、dist/）
├─ tests/                     后端测试；verification/ 为实验子系统的测试
├─ verification/              独立验证实验子系统，与产品后端分开管理
├─ eval/                      LLM 评估套件、smoke 与公开基准适配（contract_nli/）
├─ rules/general_commercial/  运行时中文规则库（patterns / presence）
├─ migrations/                19 个 Alembic 迁移
├─ scripts/                   运维、评估集构建与验证探针
├─ security/                  NLTK 回补补丁与供应链校验
├─ knowledge/                 RAG 演示知识库
├─ samples/                   5 份演示合同
├─ deploy/                    本地 Compose 覆盖与 MinIO 配置
├─ docs/                      设计规格、运维 runbook、评审与计划
│  └─ archive/2026/           一次性 pilot / smoke / verification 运行记录
└─ data/ artifacts/ backups/  运行时数据与本地归档（均被 Git 忽略）
```

结构约定：

- `verification/` 是独立实验子系统（40 个模块，已移出 `app/`）：产品代码不 import 它，`tests/verification/`、`eval/contract_nli/` 与 `scripts/probe_*` 通过它运行离线验证；生产镜像不复制实验模块，`scripts/` 采用[明确的运行脚本清单](docs/production.md#镜像内脚本边界2026-10-28)。
- 分层方向是 `routers → services → ports / repositories`：服务层不 import FastAPI 或具体适配器，持久化异常与契约放在 `app/ports/`，由 `tests/test_store_ports.py` 做一致性校验。详见[分层解耦规格](docs/specs/spec_layered_decoupling.md)。
- `docs/` 顶层只放仍然有效的规格与 runbook，带日期的一次性运行记录进 `docs/archive/<年份>/`；分类索引见 [docs/README.md](docs/README.md)。
- 根目录不存放一次性实验输出。跑测试、pilot 或 release candidate 请落在 `data/`、`backups/` 或系统临时目录，相关命名已由 `.gitignore` 覆盖。

## 环境要求

- Python 3.12
- Node.js 22 与 npm
- PostgreSQL 16，生产或完整治理流程必需
- Docker Desktop 与 Docker Compose，可选但推荐
- DeepSeek API Key，可选；未配置时仍可运行规则审查

Windows 命令示例默认使用 PowerShell 7（`pwsh`）。

## 本地开发

仅演示规则审查、无需启动 PostgreSQL/Redis 时，可在已有依赖和登录账号的环境中打开两个终端：

```powershell
.\.venv\Scripts\python.exe -m scripts.run_local_demo
```

```powershell
npm.cmd run dev --prefix frontend
```

访问 `http://127.0.0.1:5173/`，API 地址保留默认 `/api`。该入口只监听本机，显式使用 development、内联任务和独立的 `data/outputs/local-demo/reports` 文件存储，关闭外部模型、RAG、Redis 与 OCR，保留 `.env` 中已有的登录身份和会话密钥；不会改写 `.env` 或覆盖生产报告。它只支持单租户演示，不用于生产部署或持久 worker 验收。首次使用仍需按下方步骤安装依赖、配置 `.env` 并创建登录账号。前端改用其他端口时，通过 `--frontend-port` 同步设置允许来源。

完整数据库开发环境按以下步骤启动：

1. 创建环境并安装依赖：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install "pip==25.1"
python -m pip install --require-hashes -r requirements-dev.lock.txt
python scripts/apply_nltk_patch.py
python -m unittest security.nltk_backport.regression -q
npm.cmd ci --prefix frontend
Copy-Item .env.example .env
python -m scripts.bootstrap_local_users
```

最后一条命令会创建管理员、规则提议者和审批者三个本地登录账号；已有 actor 元数据时会复用其角色权限。密码分别写入
`data/secrets/users/*.password.txt`，会话签名密钥写入 `data/secrets/session-secret.txt`，这些文件均被 Git 忽略。
启动前端后，在“系统设置”输入用户名和密码即可登录。需要轮换时执行
`python -m scripts.bootstrap_local_users --rotate`，然后重启后端和 worker。

2. 选择存储模式：

- 仅体验同步审查：在 `.env` 中将 `DATABASE_URL` 留空，报告写入 `REPORT_STORE_DIR`。该模式不提供多租户隔离和完整规则治理。
- 完整开发环境：启动 PostgreSQL，填写 `DATABASE_URL`，然后执行迁移。

```powershell
python -m alembic upgrade head
```

使用非 `default` 租户凭证前先幂等预置租户：

```powershell
python scripts/provision_tenant.py --tenant-id tenant-a --display-name "Tenant A"
```

3. 启动后端和前端：

```powershell
python -m uvicorn app.api:app --host 127.0.0.1 --port 18081
```

```powershell
npm.cmd run dev --prefix frontend
```

打开 `http://127.0.0.1:5173/`。后端状态接口为 `http://127.0.0.1:18081/health`，
容器存活和流量就绪探针分别为 `/health/live`、`/health/ready`，OpenAPI 文档为
`http://127.0.0.1:18081/docs`。

## Docker Compose

先从模板创建本地配置，并修改 PostgreSQL 与 Redis 密码：

```powershell
Copy-Item .env.example .env
python -m scripts.bootstrap_local_users
docker compose up --build
```

打开前端后，在“系统设置”中使用 `data/secrets/users/` 下对应用户的用户名和密码文件。
脚本可重复执行并校验现有登录配置；只有显式传入 `--rotate` 才会生成新密码和会话密钥。轮换后需执行
`docker compose up -d --force-recreate backend worker frontend` 使新配置生效。

默认服务：

| 服务 | 地址 | 说明 |
| --- | --- | --- |
| `frontend` | `http://127.0.0.1:5173` | Nginx 托管 Vue，并代理 `/api` |
| `backend` | `http://127.0.0.1:18081` | 容器内监听 18080；宿主端口由 `BACKEND_HOST_PORT` 控制 |
| `postgres` | `127.0.0.1:5432`（可配置） | 通过 `POSTGRES_HOST_PORT` 修改宿主端口；容器内部始终使用 5432 |
| `worker` | Compose 内部服务 | 持久化领取并执行异步审查任务 |

三个对外服务的宿主机端口默认都只绑定 `127.0.0.1`。`migrate` 和 `volume-init` 是启动阶段
的一次性服务，不暴露端口。需要从其他主机访问时，应显式设置
`FRONTEND_HOST_BIND`、`BACKEND_HOST_BIND` 或 `POSTGRES_HOST_BIND`，并同步配置认证、
`TRUSTED_HOSTS`、CORS 和外围网络策略。

默认由独立 worker 执行任务，API 只负责持久化入队：

```env
JOB_RUN_INLINE=false
```

```powershell
docker compose up --build
```

API 和 worker 必须连接同一 PostgreSQL，并共享 `REPORT_STORE_DIR` 下的任务载荷。规则签名 PEM 文件应放入 gitignored 的 `data/secrets/`，Compose 会只读挂载到 `/run/secrets/contract-agent/`。不要在仓库、镜像或 Compose 文件中保存明文凭证。

## 配置

完整模板见 `.env.example`，常用配置如下：

| 变量 | 默认值 | 用途 |
| --- | --- | --- |
| `APP_ENVIRONMENT` | `development` | `production` 会启用严格安全校验 |
| `APP_API_KEY` | 空 | 单凭证兼容模式；生产必须配置它或多凭证 JSON |
| `APP_API_CREDENTIALS_JSON` | 空 | 多账号凭证元数据，只允许 SHA-256 摘要，不接受明文 key |
| `APP_USERS_JSON` | 空 | 用户登录元数据，只保存 PBKDF2 密码摘要和角色权限 |
| `APP_SESSION_SECRET_FILE` | `data/secrets/session-secret.txt` | HttpOnly 登录会话签名密钥 |
| `LOGIN_RATE_LIMIT_FAILURES` | `8` | 单个 IP 与用户名摘要在窗口内允许的登录失败数 |
| `LOGIN_RATE_LIMIT_IP_FAILURES` | `32` | 单个 IP 在窗口内允许的总登录失败数，防止轮换用户名绕过账户级预算 |
| `LOGIN_RATE_LIMIT_WINDOW_SECONDS` | `60` | 登录失败计数窗口 |
| `LOGIN_RATE_LIMIT_BLOCK_SECONDS` | `60` | 达到阈值后的应用层阻断时间 |
| `LOG_FORMAT` | `json`（Compose） | `json` 输出结构化日志；本地源码运行默认 `text` |
| `READINESS_CACHE_SECONDS` | `10` | 多租户规则就绪检查缓存时间；设为 `0` 可关闭缓存 |
| `TRUSTED_PROXY_NETWORKS` | loopback | 可提供 `X-Forwarded-For` 的反向代理网段；生产应收窄到实际代理网络 |
| `BACKEND_IMAGE` | `contract-agent-backend` | backend、worker、迁移和数据卷初始化服务共用的 Python 镜像名；发布时可替换为带版本或 digest 的镜像 |
| `POSTGRES_HOST_PORT` | `5432` | PostgreSQL 宿主机映射端口；Windows 端口冲突时可改为 `55432`，容器内部仍为 `5432` |
| `BACKEND_HOST_PORT` | `18081` | 后端宿主机映射端口；Vite 开发代理默认连接该端口 |
| `DATABASE_URL` | 空 | 非 Compose 部署的 PostgreSQL 连接；Compose 自动为 API/worker 配置受限账号 |
| `REPORT_STORE_DIR` | `data/reports` | 本地报告和任务载荷目录 |
| `CONTRACT_STORE_DIR` | `data/contracts` | 已上传合同原文件目录；Compose 与 worker 共用数据卷 |
| `MAX_PDF_PAGES` | `300` | 单个 PDF 最大页数 |
| `REVIEW_MAX_CONCURRENCY` | `4` | 同步审查的进程内并发上限；超限返回 429 + Retry-After，`0` 表示不限制 |
| `PDF_PARSE_TIMEOUT_SECONDS` | `30` | 隔离 PDF 解析进程的最大执行时间 |
| `DEEPSEEK_API_KEY` | 空 | 启用真实 LLM 审查 |
| `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` | 空 | 覆盖 `DEEPSEEK_*`，接入其他 OpenAI 兼容模型 |
| `EMBEDDING_*`、`MILVUS_*` | 见 `.env.example` | 向量服务与 Milvus 连接；按 [RAG 文档](docs/rag.md) 配置 |
| `RAG_ENABLED` | `false` | 启用按租户检索并附加法律/制度依据 |
| `RAG_LLM_ENABLED` | `false` | 在检索基础上启用依据辅助模型判断；遵循租户外发策略 |
| `RAG_TOP_K` / `RAG_MAX_CLAUSES` | `3` / `50` | 单条款检索结果数与单次审查条款上限 |
| `REDIS_PASSWORD` | 需设置 | Compose 内 Redis 的密码，使用 URL-safe 字符 |
| `REDIS_URL` | 空 | 源码模式可选 Redis 地址；配置后共享合同审查结果缓存，未设置时使用进程内缓存 |
| `LLM_TENANT_POLICIES_JSON` | 空 | 按租户控制是否允许原文发往外部 LLM |
| `LLM_MAX_CONCURRENCY` | `8` | 单次合同条款并发数 |
| `LLM_GLOBAL_MAX_CONCURRENCY` | `16` | 单进程全租户 LLM 全局并发上限 |
| `LLM_TENANT_MAX_CONCURRENCY` | `8` | 单租户 LLM 并发上限 |
| `LLM_MAX_REVIEW_CLAUSES` | `200` | 每份合同最多发送给模型审查和分类的条款数；超出部分使用关键词分类 |
| `LLM_MAX_OUTPUT_TOKENS` | `1200` | 单条款 LLM 输出 token 上限 |
| `LLM_CACHE_MAX_ENTRIES` | `1024` | 单 Agent 进程内有界 LLM 审查结果缓存 |
| `LLM_CACHE_TTL_SECONDS` | `3600` | Redis 中合同审查结果的过期秒数；设为 `0` 关闭共享结果缓存 |
| `OCR_ENABLED` | `false` | 扫描版 PDF 文本层为空时启用可选 PaddleOCR 回退；需安装 `requirements-ocr.txt` |
| `OCR_TIMEOUT_SECONDS` | `120` | OCR 子进程最长运行秒数 |
| `JOB_RUN_INLINE` | `false` | `false` 时由独立 worker 消费任务；生产禁止设为 `true` |
| `WORKER_TENANT_IDS` | `default` | worker 可轮询的租户白名单 |
| `WORKER_METRICS_PORT` | `9101`（Compose） | Worker Prometheus 私网端口；不映射宿主，源码运行默认关闭 |
| `ITERATION_AUTO_PROMOTE_ENABLED` | `false` | 是否允许满足条件的 auto 流程；生产默认关闭 |
| `RULE_ARTIFACT_SIGNING_*` | 空 | Ed25519 规则制品签名与验签配置 |

未配置 `DEEPSEEK_API_KEY` 时，规则审查照常工作。开发环境默认允许外部模型处理原文；生产环境默认拒绝，必须按租户显式授权：

```env
LLM_TENANT_POLICIES_JSON={"tenant-a":"allow_raw","tenant-b":"deny"}
```

启用模型且租户策略为 `allow_raw` 时，Clause Agent 使用 `clause_classify` 提示词批量分类条款；模型不可用、输出无效或超过条款上限时使用关键词分类。每批最多 8 条，单条发送前最多取 4000 字符。

生产还必须设置明确的 `CORS_ALLOW_ORIGINS`、`TRUSTED_HOSTS` 和认证配置。完整部署检查表见 `docs/production.md`。

## 身份、权限与租户隔离

前端操作员通过 `POST /auth/login` 使用用户名和密码登录，服务端设置 HttpOnly 会话 Cookie；退出调用
`POST /auth/logout`。切换身份等价于退出后使用另一个用户登录。`APP_USERS_JSON` 只保存 PBKDF2 密码摘要以及以下身份元数据：

```json
[
  {
    "username": "contract-maker",
    "actor_id": "contract-maker",
    "tenant_id": "tenant-a",
    "roles": ["rule_proposer"],
    "scopes": ["contract:review", "evaluation:read", "evaluation:write", "rules:read", "rules:test", "iteration:read", "iteration:evaluate"],
    "password_hash": "pbkdf2_sha256:600000:<salt>:<digest>",
    "enabled": true
  }
]
```

后端通过 `/auth/me` 返回权威能力投影，前端据此展示功能，但所有写操作仍由后端校验角色和 scope。API Key 仍仅供受控自动化客户端使用，不再出现在前端界面。关键权限包括：

- `contract:review`：创建审查、复核发现和修改正文。
- `evaluation:read|write|verify`：读取、维护和独立复核真实样本。
- `rules:read|test`：查看和测试规则。
- `rules:break_glass`：管理员直接编辑、删除、回滚规则的紧急权限。
- `iteration:evaluate|read|delete|approve|deploy|rollback`：受治理规则发布流程。
- `reports:delete`、`audit:read`：删除报告、读取审计日志。

PostgreSQL 模式按 `tenant_id` 隔离业务数据，并通过 RLS 和事务上下文提供纵深防护。真实样本和规则晋级执行 maker-checker 约束，提议者不能审批自己的产物。

## 主要 API

| 领域 | 端点示例 |
| --- | --- |
| 系统与身份 | `POST /auth/login`、`POST /auth/logout`、`GET /auth/me`、`GET /health`、`GET /security/policy` |
| 合同上传与列表 | `POST /contracts/upload`、`GET /contracts` |
| 合同审查与 Agent 状态 | `POST /contracts/{id}/review`、`GET /tasks/{id}` |
| 同步审查 | `POST /review`、`GET /reports`、`GET /report/{id}` |
| 人工复核 | `PATCH /report/{id}/finding/{finding_id}`、`POST /report/{id}/findings` |
| 合同修改与导出 | `PATCH /report/{id}/clause/{clause_id}`、`GET /report/{id}/contract-docx`、`GET /report/{id}/pdf` |
| 后台任务 | `POST /review-jobs`、`GET /review-jobs/{id}`、`POST /review-jobs/{id}/retry` |
| 规则 | `GET /rules`、`POST /rules/test`、`POST /rules/versions`、`GET /rules/versions/latest-diff` |
| 真实样本 | `POST /evaluation/real-samples`、`POST /evaluation/real-samples/{id}/verify` |
| 反馈与候选 | `GET /feedback/summary`、`POST /feedback/rule-improvements/{rule_id}/rule-candidate` |
| 评估 | `POST /evaluation/runs`、`GET /evaluation/summary`、`GET /evaluation/holdout-summary` |
| 迭代 | `POST /iterations`、`POST /iterations/{id}/approve`、`POST /iterations/{id}/canary`、`POST /iterations/{id}/rollback` |

`POST /review` 和 `POST /review-jobs` 使用 `multipart/form-data`，其中 `file` 为合同文件，`review_perspective` 可取 `neutral`、`party_a` 或 `party_b`。历史字段 `span_extraction` 仅用于兼容旧请求，不会启动 CUAD 或外部 Span 模型。

`POST /contracts/upload` 同样使用 `multipart/form-data` 的 `file` 字段，返回合同元数据；上传本身不会启动审查。`GET /contracts` 返回按创建时间倒序的游标分页列表，不暴露服务器文件路径或文件摘要。

上传后调用 `POST /contracts/{id}/review` 创建异步任务，返回 `task_id`。`GET /tasks/{id}` 返回任务状态、当前 Agent 和四个 Agent 的状态与耗时。任务重试复用同一 `task_id` 的 LangGraph checkpoint，从上一个已完成的 Agent 继续执行。配置 PostgreSQL 时 checkpoint 持久保存；本地 JSON 模式使用进程内 checkpoint。
新合同任务的 Agent 执行记录保存在 PostgreSQL；旧 `/review-jobs` 任务的逐 Agent 状态来自 Redis，保留一小时。

`GET /rules/versions`、`GET /evaluation/real-samples` 和 `GET /feedback/rule-candidates` 使用游标分页，统一返回 `{items, next_cursor, has_more}`。继续加载时原样传回 `next_cursor`；游标由服务端按 `(created_at, id)` 生成，客户端不应解析或自行拼接。

## 规则迭代

推荐从一份签名基线开始管理规则：

1. 使用真实合同审查并选择中立、甲方或乙方视角。
2. 人工逐条确认风险或标记误报；对漏报使用补充发现。
3. 必要时直接修改合同原文并导出 DOCX 修改稿。
4. 将已裁决反馈转为真实样本或规则候选。
5. 由独立复核者验证真实样本的期望命中和禁止命中。
6. 使用覆盖矩阵和评估仪表盘观察漏报、误报及高优先级主题。
7. 在迭代控制台创建 `shadow` 或 `manual` 迭代，候选在隔离工作区运行企业评估。
8. 检查逐项质量门禁、样本来源和签名制品，由不同审批者批准。
9. 通过灰度观察后晋级；发现回归时生成新的回滚版本，保留完整审计链。

旧候选 `accept` API 固定拒绝直接修改生产 runtime。`POST /iterations/autonomous-cycle` 可以从高优先级已裁决反馈生成去重候选并运行 shadow；即使启用 auto，仍需独立审批者批准评估制品。

发布门禁只使用经过治理并完成复核的真实样本计算 `min_cases`。`samples/` 和 smoke 数据只用于流程冒烟，不会伪装成真实覆盖率。

生产数据库若存在空规则快照或旧 unsigned 历史版本，可先预览再修复：

```powershell
python -m scripts.repair_production_rule_baseline --help
```

脚本的行为、前置条件和回滚方式见 `docs/spec_production_rule_baseline_repair.md`。

## 测试与质量门禁

后端单元、集成及 PostgreSQL 测试：

```powershell
$env:TEST_DATABASE_URL="postgresql://<user>:<password>@127.0.0.1:<port>/<isolated_test_db>"
$env:DATABASE_URL=$env:TEST_DATABASE_URL
python -m alembic upgrade head
python -m pytest -q
```

默认测试命令要求显式提供隔离的 `TEST_DATABASE_URL`，避免集成测试被静默跳过。
本机没有现成数据库时，用脚本起一个一次性容器（自动迁移、跑完即删）：

```powershell
pwsh scripts/run_postgres_tests.ps1
pwsh scripts/run_postgres_tests.ps1 -TestPath "tests/test_postgres_*.py"
```
只运行不依赖 PostgreSQL 的单元/API 测试时，必须明确使用：

```powershell
python -m pytest -q --allow-missing-postgres
```

前端单元测试、类型检查和构建：

```powershell
npm.cmd run test --prefix frontend
npm.cmd run build --prefix frontend
```

Playwright 用户流程：

```powershell
npx.cmd playwright install chromium
npm.cmd run test:e2e --prefix frontend
```

Locust 压测使用独立依赖，压测工具不会安装进生产镜像：

```powershell
python -m pip install --require-hashes -r requirements-performance.lock.txt
python scripts/apply_nltk_patch.py
python -m unittest security.nltk_backport.regression -q
locust -f tests/performance/locustfile.py --host=http://127.0.0.1:18081
```

评估与静态发布检查：

```powershell
python scripts/build_enterprise_eval_suite.py --check
python -m eval.run_eval
$env:ALLOW_ONLINE_SMOKE='1'
python -m eval.smoke_e2e
python -m compileall app
docker compose config --quiet
```

验证实验子系统（顶层 `verification/`）使用独立锁文件与独立 CI job，不混入生产依赖：

```powershell
python -m pip install --require-hashes -r requirements-verification.lock.txt
python -m pytest tests/verification -q
```

GitHub Actions 的 `Release Quality` 工作流执行 Python 测试、Vue 测试与构建、Playwright、Compose 校验以及 backend、worker 和 frontend 镜像构建。backend、worker、迁移和数据卷初始化服务共用同一个 Python 镜像，避免发布时不同服务运行不同代码版本。手动触发的 `governed-release-gate` 还要求私有 holdout，并以 `--fail-on-gate` 阻止未达标版本发布。

NLTK 使用[经完整性校验的本地安全补丁](security/nltk_backport/README.md)，保留 LlamaIndex。当前尚无真实标注 holdout，正式验收仍被拦截；数据准备完成后按[私有 holdout 流程](docs/private_holdout.md)导出、校验并配置 Secret。

每次提交的实际通过数量、镜像构建结果和浏览器报告以 GitHub Actions 对应运行产物为准，
README 不维护容易失真的固定计数。数据库迁移 head 为 `20261029_0020`；该版本新增任务轮次时间字段。
此前的 `20260817_0016` 使用 Alembic autocommit block 并发创建 `(tenant_id, created_at DESC, report_id DESC)` 报告分页索引。
runtime 角色通过租户约束的安全函数清理终态迭代 canary 数据，不获得 canary 表级 DELETE 权限。

## 安全与可靠性约定

- `.env`、`data/secrets/`、报告、日志、Playwright 产物和临时探针均被 `.gitignore` 排除。
- 数据库迁移当前位于 Alembic `20261029_0020`；生产环境升级前应先确认迁移账号具备创建表、并发创建索引、会话撤销表和向 `contract_agent_runtime` 授权的权限。
- 登录失败预算在 PostgreSQL 部署中写入共享 `login_rate_limits` 表，多个 backend/worker 副本共同使用同一预算；JSON Store 仅作为开发回退，不能提供跨副本限流。
- 任务载荷删除采用租户隔离的持久化清理队列；报告/死信删除先入队，文件删除成功后确认，失败会按退避策略重试。
- PostgreSQL 备份和隔离恢复演练见 `docs/backup_restore.md`；生产备份必须进入加密对象存储，禁止把密钥或未加密 dump 放入仓库。
- backend `/metrics` 必须使用具有 `metrics:read` scope 的显式凭证直连内部端口；Docker 前端固定对 `/api/metrics` 返回 404。Worker 指标仅在 Compose 私网 `9101` 暴露。
- runtime、开发/CI 和压测分别使用 `requirements.lock.txt`、`requirements-dev.lock.txt`、`requirements-performance.lock.txt`；三者均带 SHA-256 hashes，禁止发布流程从范围版本直接安装。
- 上传采用 1 MiB 分块限流；PDF/DOCX 校验实际格式，DOCX parser 在 XML 解压前执行 ZIP 条目、解压体积和压缩比校验，明显二进制 TXT 会被拒绝。
- 后台 worker 每轮补偿扫描已终态任务的残留载荷；文件系统瞬态清理失败会在后续批次重试，死信仍遵循独立保留期。
- `/health/ready` 对多租户规则检查使用短 TTL 缓存，并在 `checks` 中返回数据库、LLM 配置和磁盘状态；临界磁盘或检查异常返回 503。
- 第三方解析失败统一返回可识别的客户端错误；所有条款执行 1500 字硬上限切分，避免超长 Prompt。
- 报告 schema 当前为 `1.3`，包含不可变内容哈希、规则 snapshot/revision/artifact 身份和流水线完整性；旧 `1.1/1.2` 报告以兼容模式读取。
- 后台任务使用 worker 所有权和租约；可重试异常指数退避，超过上限进入 dead letter。
- PostgreSQL 缺少 `contract_agent_runtime` 时，非生产环境按降级策略运行，生产环境 fail-closed，避免半迁移状态下无条件 `SET ROLE` 崩溃。
- 创建后台任务支持 `Idempotency-Key`，客户端超时后重试不会重复创建任务。
- PostgreSQL schema 由 Alembic 管理；应用拒绝使用未迁移的 schema。
- 规则制品使用 Ed25519 签名，运行时验签失败不会静默加载。
- 审计日志采用追加式哈希链，规则变更、样本治理和迭代决策可追溯。
- 报告创建、任务完成、任务失败/重试、反馈样本和规则候选的 PostgreSQL 写入与审计事件原子提交。
- 过期死信的批量删除与 `job.retention_purged` 审计事件共用事务；规则晋级和回滚的版本 ID 冲突会校验完整 payload，不会静默接受不同内容。
- 规则测试接口失败时前端显示明确错误；退出登录会清理当前任务并停止轮询，避免失效会话持续请求。
- 生产环境强制 PostgreSQL；JSON Store 仅用于单进程开发和测试。
- PDF 下载提供二进制端点和受同一认证保护的 Base64 回退端点；前端会校验长度和 PDF 魔数。

## 产品边界

- 当前主线是中文商务合同规则审查和受治理规则迭代，不维护英文确定性规则库。
- 系统提供法律风险初筛和审查辅助，不替代执业律师的最终法律意见。
- 外部 LLM 可能处理合同原文，生产环境必须经过租户授权、数据合规和供应商风险评估。
- DOCX 修改稿以当前解析后的条款文本重新生成，可继续编辑，但不保证还原原文件的复杂排版、批注或修订痕迹。
- 本地 JSON 模式仅适合单进程开发体验，不具备 PostgreSQL 多租户、审计链和完整治理能力。

## 文档索引

- 完整分类索引：[docs/README.md](docs/README.md)（架构、安全与治理、评估与迭代、交付与运维、归档）。
- 常用入口：[生产化说明](docs/production.md)、[多 Agent 架构](docs/multi_agent_architecture.md)、[RAG 检索](docs/rag.md)、[私有 holdout](docs/private_holdout.md)、[备份恢复 runbook](docs/backup_restore.md)、[合同命题核验契约](docs/specs/spec_contract_verification_v1.md)。
- 计划与评审：[项目结构与优化计划](docs/optimization_plan_20261026.md)、[项目全面审查报告](docs/project_review_20260903.md)、[作品集方向建议](docs/agent_portfolio_job_alignment_2026-10-14.md)。
- 历史运行记录（provider 探针、pilot、streaming、verification 阶段报告）统一归档在 [docs/archive/2026/](docs/archive/2026/)，不再随代码更新。

## License

仓库当前未声明开源许可证。未经版权所有者明确授权，不应假定代码可被复制、分发或用于商业部署。

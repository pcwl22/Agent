# 多 Agent 架构与报告交付（0.2.0）

0.2.0 为当前分支开发版本。正式发布仍需独立人工复核的真实私有 holdout；没有真实标注样本时，保持发布门禁阻断。界面演示、公开规则评估和合成合同回归只验证各自覆盖的行为。

## 执行链路

```mermaid
flowchart LR
  UI[Vue 合同与任务] --> API[FastAPI 上传/创建任务]
  API --> PG[(PostgreSQL / 租户 RLS)]
  PG --> Worker[独立 worker / 租约与重试]
  Worker --> Supervisor[LangGraph Supervisor]
  Supervisor --> Document[Document Agent / 解析与可选 OCR]
  Document --> Clause[Clause Agent / 切分与分类]
  Clause --> Risk[Risk Agent / 规则与可选模型]
  Risk --> RAG[LlamaIndex / Milvus 检索]
  RAG --> Report[Report Agent / JSON 与 Markdown]
  Report --> PG
  UI --> Task[GET /tasks/id]
  Task --> PG
  Task --> Redis[(Redis / 实时进度缓存)]
  PG --> Export[按当前修订导出 Markdown/PDF/DOCX]
```

四个 Agent 使用同一 `ContractState`，Supervisor 根据已完成步骤选择下一节点。Document 解析失败会跳转到 Report，生成明确标记失败/降级的报告，不把未执行步骤当成成功。Risk 子图依次运行规则、知识检索、依据关联、原有模型审查、可选依据辅助判断、合并和汇总。

PostgreSQL 保存合同元数据、任务链接、Agent 执行记录、报告和 checkpoint。worker 在失败重试时恢复 checkpoint，避免重复执行已完成的步骤。Redis 保存短期实时进度，缓存不可用时回退持久化记录；已结束任务的持久化执行记录优先于缓存。源码单租户开发可用 JSON/进程内存，但跨进程持久化恢复应使用 PostgreSQL，实时显示正在执行的步骤应配置共享 Redis。

任务 `succeeded` 表示已生成报告，报告的 `pipeline_status` 才表示审查完整性。可选模型未启用时按配置执行规则审查；已启用步骤的模型或检索失败可生成 `degraded` 报告，界面和导出都保留该标记。终止后未执行的 Agent 可保持等待状态。

## 合同、任务与报告接口

接口均要求 `contract:review` 权限，使用当前认证租户的仓储视图。列表不暴露文件路径、哈希或用户标识。

| 接口 | 行为 |
| --- | --- |
| `POST /contracts/upload` | multipart `file`，保存 PDF/DOCX/TXT 并返回合同 ID |
| `GET /contracts?limit=50&cursor=...` | 游标分页，返回最新保留任务的 ID、状态和报告 ID |
| `POST /contracts/{id}/review?review_perspective=neutral` | 创建审查任务，返回 `task_id`；视角另支持 `party_a` / `party_b` |
| `GET /tasks/{id}` | 总体状态、当前 Agent、四步状态/耗时、报告 ID |
| `GET /contracts/{id}/report?format=json` | 当前最新任务的持久化报告，并以 `risks` 提供按严重程度排序的发现；兼容 `findings` |
| `GET /contracts/{id}/report?format=markdown\|pdf\|docx` | 当前最新报告的下载内容 |
| `GET /report/{id}/export?format=markdown\|pdf\|docx` | 按报告 ID 导出指定历史报告的当前修订 |

合同未审查或最新任务仍在执行/失败时，报告接口返回 409；合同或已关联的报告不存在时返回 404。新审查开始后不会返回上一任务的报告。最新按 `(created_at, job_id)` 排序；删除报告可能同时删除关联任务，此时列表以剩余任务为准。指定报告 ID 的既有归档接口继续可用。

Report Agent 首次组装报告时产生 Markdown 并保存在图状态中。后续下载每次读取当前持久化 `ReviewReport`，因此人工复核、误报裁决和修改建议更新后不使用旧缓存文本。导出不发起模型调用。Markdown 转义外来 HTML/Markdown，DOCX 过滤非法 XML 字符；下载记录对应格式的审计事件，并返回 `Cache-Control: no-store`。

报告 DOCX 与合同修改稿 DOCX 是不同产物：前者包含报告概览、风险、建议、引文与法律依据；后者使用既有 `/report/{id}/contract-docx` 接口导出修改后的合同正文。PDF 原有接口保持兼容。

### 风险关注分

`risk_score` 是 0–100 的确定性关注分：待复核/已确认的高危每项 25、中危 10、低危 3、提示 0，求和封顶 100。误报和已处理项不计分。报告不是 `complete` 时返回 `null`，界面显示“暂不评分”。人工修改状态会重新计算，传入旧分数字段不会覆盖计算值。

分级数量仍统计全部发现，方便保留复核历史，因此可能与当前计分项数不同。这是透明的展示规则，尚未经真实样本校准，不表示风险概率、合同合法性或模型置信度。

`legal_basis` 展示检索校验后的来源、章节和节选；没有检索依据时不补造法律引用。检索配置、租户外发策略与导入步骤见 [RAG 文档](rag.md)。

## Compose 部署

1. 复制 `.env.example` 为 `.env`，设置 PostgreSQL、Redis 密码和认证配置。已有 `.env` 应逐项更新，不覆盖本地凭据。生产配置见 [部署文档](production.md)。
2. 本地规则审查可保持 `RAG_ENABLED=false`、`RAG_LLM_ENABLED=false`，执行 `docker compose up --build -d`。
3. 使用内置知识检索时设置 `MILVUS_MINIO_PASSWORD`、Embedding 服务、`MILVUS_URI=http://milvus-standalone:19530` 及租户策略，执行 `docker compose --profile rag up --build -d`。外部 Milvus 可省略该 profile。
4. 确认 `docker compose ps` 中 backend、worker、frontend、postgres、redis 正常；启用 rag 时还应有 Milvus、etcd、MinIO。导入知识后在“合同与任务”上传合同，查看进度和报告。

backend 与 worker 使用同一镜像、数据库、上传目录和 Redis 配置。Compose 的 `migrate` 服务完成迁移及运行账号配置后启动 backend，worker 等待 backend 健康后运行。Milvus、etcd、MinIO 默认不映射宿主端口。请勿将集成测试指向部署数据库。

| 变量 | 用途 |
| --- | --- |
| `DATABASE_URL` | 源码模式 PostgreSQL 连接；Compose 由数据库配置构造 |
| `JOB_RUN_INLINE=false` | 独立 worker 执行任务，适合部署 |
| `WORKER_TENANT_IDS` | worker 可处理的已开通租户 |
| `REDIS_URL` / `REDIS_PASSWORD` | 跨进程实时进度与短期缓存 |
| `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` | 可选模型连接；沿用兼容的 DeepSeek 配置 |
| `EMBEDDING_*`、`MILVUS_*` | Embedding 与知识索引连接 |
| `RAG_ENABLED` / `RAG_LLM_ENABLED` | 检索与依据辅助模型判断独立开关 |
| `OCR_ENABLED` | 扫描 PDF 可选 OCR；需安装额外依赖 |
| `APP_VERSION` | 可选运行时版本覆盖，默认 0.2.0 |

NLTK 仍使用项目维护的回补补丁。每次安装锁文件后执行 `python scripts/apply_nltk_patch.py`；Docker/CI 已接入。检查 `python scripts/apply_nltk_patch.py --check` 与 `python scripts/audit_dependencies.py --output-dir artifacts`，不以忽略漏洞代替修复证据。

## 验证

- 后端覆盖三种仓储、最新任务选择、跨租户隔离、报告格式内容、转义、分数和 checkpoint。
- Vitest 覆盖任务生命周期、取消、重试与鉴权错误；Playwright 覆盖桌面/手机上传到下载、深链接恢复和离开页面停止轮询。
- 完整回归需设置隔离 `TEST_DATABASE_URL`；设置 `TEST_MILVUS_URI` 增加真实向量服务验证。仅无数据库单元/API 回归使用 `--allow-missing-postgres`。
- 真实 API/worker 冒烟可使用合成合同和本地模拟 Embedding 验证进程间流程；这不构成真实标注准确率证据。

私有 holdout 的导出、验证与 Secret 配置见 [操作说明](private_holdout.md)。未收集到合格真实样本前，不运行必然缺数据失败的受控发布，也不创建伪标签绕过门禁。

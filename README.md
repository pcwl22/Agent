# 合同智能审查 Agent

面向商务合同的本地/私有化初审工具。上传 PDF、DOCX、DOC 或 TXT 合同后，系统会解析正文、切分条款、执行规则库、可选调用 DeepSeek 语义审查与 CUAD Span 证据抽取，生成带依据、风险等级、原文定位、人工复核状态和 PDF 导出的审查报告。

当前项目形态是 **FastAPI 后端 + Vue 3 前端**。旧 Streamlit 前端已移除，Vue 是唯一维护的前端。

## 核心能力

- 文档解析：支持 PDF / DOCX / DOC / TXT，统一进入条款切分流水线。
- 规则审查：YAML 规则库，支持关键词、正则、缺失条款、合同类型路由、排除条件和版本回滚。
- 文本规范化：识别全角数字、中文数字、百分数、万分数、日期周期等真实合同写法。
- 合同类型识别：根据文件名与正文关键词推断租赁、劳动、采购、销售、技术、担保等合同类型。
- LLM 审查：DeepSeek OpenAI-compatible API，结构化输出、pydantic 校验、失败重试、线程池并发审查条款。
- Span 证据抽取：可选本地 CUAD 模型，用于定位价格限制、任意解除、最惠条款、竞业限制等证据片段。
- 报告交付：风险汇总、原文高亮、发现列表、修改建议、人工复核状态、PDF 导出。
- 平台能力：API key 鉴权、PostgreSQL/JSON 持久化、后台审查任务、审计日志、历史报告、规则评估仪表盘。

## 运行流程

```text
上传合同
  -> 解析文本
  -> 条款切分
  -> 合同类型识别
  -> 规则引擎
  -> LLM 并发逐条审查
  -> 可选 Span 证据抽取
  -> 去重合并
  -> 风险汇总 + trace
  -> 持久化报告 / 任务 / 审计日志
  -> Vue 工作台展示与 PDF 导出
```

## 项目结构

```text
app/
  api.py              FastAPI app 装配入口
  routers/            按领域拆分的 API 路由
    reports.py        上传审查、报告 CRUD、PDF、人工复核、条款修改
    jobs.py           后台审查任务
    rules.py          规则查看、编辑、版本、测试
    evaluation.py     样本评估、真实样本、反馈汇总
    system.py         health、安全策略、审计日志
  schemas.py          API DTO / response schema
  api_state.py        进程内 cache
  api_helpers.py      store、audit、report/job helper
  dependencies.py     store / agent / settings 注入工厂
  agent.py            审查流水线编排
  parser.py           文件解析与条款切分
  rule_engine.py      YAML 规则加载、匹配、版本管理
  llm_reviewer.py     DeepSeek 结构化审查
  cuad_span_extractor.py
  storage.py          JSON store + InMemoryStore
  postgres_store.py   PostgreSQL store
  report_pdf.py       PDF 报告导出
rules/                YAML 规则库
samples/              合成评估样本
eval/                 离线评估与冒烟脚本
frontend/             Vue 3 + Vite 前端
tests/                pytest 测试
  fixtures/contracts/real/
                      真实合同测试语料
docs/                 规格和生产化说明
```

## 快速开始

### 1. 安装后端依赖

```bash
conda create -n contract-agent python=3.12 -y
conda activate contract-agent
pip install -r requirements.txt
```

也可以使用已有 Python 环境；测试环境当前在 Python 3.13 下通过。

### 2. 配置环境变量

```bash
cp .env.example .env
```

常用配置：

```env
DEEPSEEK_API_KEY=sk-...
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat

APP_API_KEY=
REPORT_STORE_DIR=data/reports
DATABASE_URL=postgresql://contract_agent:contract_agent@127.0.0.1:5432/contract_agent

LLM_MAX_RETRIES=2
LLM_TIMEOUT=60
LLM_MAX_CONCURRENCY=8

SPAN_EXTRACTION_DEFAULT_ENABLED=true
SPAN_EXTRACTION_PROVIDER=local
SPAN_EXTRACTION_LOCAL_MODEL=akdeniz27/roberta-base-cuad
SPAN_EXTRACTION_LOCAL_FILES_ONLY=true
SPAN_EXTRACTION_DEVICE=auto
```

说明：

- `APP_API_KEY` 留空时关闭鉴权；设置后，除 `/health` 外的业务接口需要 `X-API-Key` 或 `Authorization: Bearer ...`。
- `DATABASE_URL` 为空时使用 `data/reports` 下的 JSON store；生产建议使用 PostgreSQL。
- `SPAN_EXTRACTION_LOCAL_FILES_ONLY=true` 表示只使用本地 Hugging Face 缓存模型，不联网下载。

### 3. 启动 PostgreSQL（可选但推荐）

```bash
docker compose up -d postgres
```

API 启动时会自动创建：

- `reports`
- `review_jobs`
- `audit_logs`

### 4. 启动后端

```bash
python -m uvicorn app.api:app --host 127.0.0.1 --port 18080
```

健康检查：

```bash
curl http://127.0.0.1:18080/health
```

### 5. 启动前端

```bash
cd frontend
npm install
npm run dev
```

打开 `http://127.0.0.1:5173`。首次进入后，在左侧系统设置中配置：

- API：`http://127.0.0.1:18080`
- API Key：与后端 `APP_API_KEY` 一致；后端未启用鉴权则留空。

## 前端页面

- 审查工作台：上传合同、同步审查、提交后台审查、查看原文和发现。
- 报告归档：查看、打开、删除历史报告。
- 规则库管理：查看、启停、编辑、测试规则，保存和回滚规则版本。
- Span 抽取模型：查看当前 Span provider、模型和默认策略。
- 评估仪表盘：查看合成样本、真实样本、CUAD 接入、规则召回和反馈统计。
- 系统设置：配置 API、API key，查看 health 与安全策略。

## 主要 API

公开接口：

- `GET /health`

报告与审查：

- `POST /review`
- `POST /review-jobs`
- `GET /review-jobs/{job_id}`
- `GET /reports`
- `GET /report/{report_id}`
- `DELETE /report/{report_id}`
- `GET /report/{report_id}/pdf`
- `PATCH /report/{report_id}/finding/{finding_id}`
- `PATCH /report/{report_id}/clause/{clause_id}`

规则与评估：

- `GET /rules`
- `PATCH /rules/{rule_id}`
- `POST /rules/test`
- `GET /rules/versions`
- `POST /rules/versions`
- `POST /rules/versions/{version_id}/rollback`
- `GET /evaluation/summary`
- `POST /evaluation/real-samples`
- `GET /evaluation/real-samples`
- `GET /evaluation/real-samples/summary`
- `GET /feedback/summary`
- `GET /feedback/rule-improvements`

系统：

- `GET /security/policy`
- `GET /audit-logs`

## 验证

后端测试：

```bash
python -m pytest
```

前端测试与构建：

```bash
cd frontend
npm run test
npm run build
```

离线评估：

```bash
python -m eval.run_eval
python -m eval.diagnose_rules
```

CUAD 相关：

```bash
python scripts/download_cuad.py
python -m eval.cuad_eval data/external/cuad/CUADv1.json
python -m eval.cuad_span_eval data/external/cuad/CUADv1.json --category "Price Restrictions" --limit 3
```

冒烟：

```bash
python -m eval.smoke_e2e
python -m eval.smoke_llm
```

PostgreSQL 集成测试：

```bash
set TEST_DATABASE_URL=postgresql://contract_agent:contract_agent@127.0.0.1:5432/contract_agent
python -m pytest tests/test_platform_upgrade.py -q
```

## 数据与安全

- `data/reports/` 用于 JSON store，本地报告内容不应提交到版本库。
- `tests/fixtures/contracts/real/` 包含真实合同测试语料，仅用于本地规则诊断和回归。
- 登记真实评估样本时，系统会对手机号、邮箱、证件号、金额做基础脱敏。
- 生产环境建议启用 `APP_API_KEY`、`DATABASE_URL`，并放在 HTTPS / 反向代理之后。
- 当前不是多租户系统；企业级用户权限、审计后台、迁移脚本和分布式任务队列仍属于后续工作。

## 技术栈

- 后端：FastAPI、pydantic v2、pydantic-settings
- 前端：Vue 3、Vite、TypeScript、Vitest
- LLM：DeepSeek API（OpenAI SDK 兼容）
- Span 模型：Transformers / Hugging Face，本地 CUAD 模型
- 文档解析：pdfplumber、python-docx
- 存储：PostgreSQL / JSON file store
- PDF：reportlab
- 测试：pytest、Vitest

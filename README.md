# 合同智能审查 Agent

面向商务合同的本地/私有化初审工具。上传 PDF、DOCX、DOC 或 TXT 合同后，系统会解析正文、切分条款、执行规则库、可选调用 DeepSeek 语义审查与 CUAD Span 证据抽取，生成带依据、风险等级、原文定位、人工复核状态和 PDF 导出的审查报告。

当前项目形态是 **FastAPI 后端 + Vue 3 前端**。旧 Streamlit 前端已移除，Vue 是唯一维护的前端。

## 核心能力

- 文档解析：支持 PDF / DOCX / DOC / TXT，统一进入条款切分流水线。
- 规则审查：YAML 规则库，支持关键词、正则、缺失条款、合同类型路由、排除条件和版本回滚。
- 文本规范化：识别全角数字、中文数字、百分数、万分数、日期周期等真实合同写法。
- 合同类型识别：根据文件名与正文关键词推断租赁、劳动、采购、销售、技术、担保等合同类型。
- 审查视角：支持中立 / 甲方 / 乙方三种立场，同时作用于规则侧命中判断和 LLM 提示词。
- LLM 审查：DeepSeek OpenAI-compatible API，结构化输出、pydantic 校验、失败重试、线程池并发审查条款。
- Span 证据抽取：可选本地 CUAD 模型，用于定位价格限制、任意解除、最惠条款、竞业限制等证据片段。
- 报告交付：风险汇总、原文高亮、发现列表、修改建议、人工复核状态、人工补充发现、条款在线修改、PDF 导出。
- 人工反馈闭环：人工复核结果可汇总为规则优化队列，并一键沉淀为真实样本或待评审规则候选，采纳后写回运行时规则并保存可回滚版本。
- 平台能力：API key 鉴权、PostgreSQL/JSON 持久化、后台审查任务、审计日志、历史报告、规则评估仪表盘。

## 运行流程

```text
上传合同（选择审查视角：中立 / 甲方 / 乙方）
  -> 解析文本
  -> 条款切分
  -> 合同类型识别
  -> 规则引擎（按合同类型和审查视角命中）
  -> LLM 并发逐条审查
  -> 可选 Span 证据抽取
  -> 去重合并
  -> 风险汇总 + trace
  -> 持久化报告 / 任务 / 审计日志
  -> Vue 工作台展示、人工复核与 PDF 导出
  -> 人工反馈沉淀为真实样本 / 规则候选 -> 采纳后写回规则并保存版本
```

## 分层边界

- API 层：`app/api.py` 只装配 FastAPI，具体接口放在 `app/routers/`；请求/响应结构集中在 `app/schemas.py`。
- 依赖层：`app/dependencies.py` 提供 settings、store、agent 的注入入口，测试可用 dependency overrides 替换真实依赖。
- 应用编排层：`app/agent.py` 串联解析、条款切分、规则、LLM、Span 抽取、合并和摘要，不承载规则展示或合同分类字典。
- 领域分类层：`app/contract_taxonomy.py` 维护合同类型 code、中文标签、识别关键词和推断逻辑。
- 规则执行层：`app/rule_engine.py` 只负责 YAML 加载、规则编译、匹配执行和运行时更新。
- 规则元数据层：`app/rule_metadata.py` 负责规则库界面的展示 ID、语言分组和适用合同类型计算，避免 UI 展示逻辑混入匹配引擎。
- 持久化层：`app/storage.py`、`app/postgres_store.py`、`app/rule_version_store.py` 分别处理报告/任务和规则版本数据。
- 前端展示层：Vue 页面通过 `/contract-types` 读取后端合同类型 taxonomy；规则展示 helper、测试文本页和审查进度状态分别拆成独立模块。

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
  contract_taxonomy.py
                      合同类型 taxonomy、中文标签和类型识别
  parser.py           文件解析与条款切分
  rule_engine.py      YAML 规则加载与确定性匹配
  rule_metadata.py    规则展示 ID、语言和适用合同类型元数据
  rule_version_store.py
                      规则版本持久化与回滚
  llm_reviewer.py     DeepSeek 结构化审查
  cuad_span_extractor.py
  storage.py          JSON store + InMemoryStore
  postgres_store.py   PostgreSQL store
  report_pdf.py       PDF 报告导出
rules/                YAML 规则库
samples/              合成评估样本
eval/                 离线评估与冒烟脚本
frontend/             Vue 3 + Vite 前端
  src/ruleDisplay.ts  规则展示 ID、风险等级、语言和范围 helper
  src/useReviewProgress.ts
                      审查进度条状态 composable
  src/components/RuleTestPage.vue
                      测试文本页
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

- 审查工作台：上传合同、选择审查视角（中立 / 甲方 / 乙方）、同步审查、提交后台审查、查看原文和发现，支持人工补充发现、修改复核状态、在线修改条款。
- 报告归档：查看、打开、删除历史报告。
- 规则库管理：查看、启停、编辑、删除、按合同类型分类规则，保存、回滚、删除规则版本，并高亮最新版本与上一版本的差异。
- 测试文本：粘贴合同条款片段，自动识别或手动选择合同类型和审查视角，快速验证当前运行时规则命中情况。
- 规则候选队列：查看人工反馈沉淀出的规则候选，采纳后写回运行时规则并保存版本，或直接驳回。
- 真实样本验证：登记、编辑、删除脱敏真实合同片段，持续验证规则在真实场景里的稳定性。
- 人工反馈沉淀：按人工复核状态汇总规则优化队列，一键沉淀为真实样本或规则候选。
- 覆盖矩阵：按风险主题查看当前检测来源和下一步补强方向。
- Span 抽取模型：查看当前 Span provider、模型和默认策略。
- 评估仪表盘：查看合成样本、真实样本、CUAD 接入、规则召回和反馈统计。
- 系统设置：配置 API、API key，查看 health 与安全策略。

### 规则标识

规则库管理界面和 `GET /rules` 响应区分 **可见规则标识** 和 **内部规则 ID**：

- `/rules` 每条规则返回 `id`、`display_id`、`language`。`display_id` 只用于界面展示，`id` 是稳定的系统主键。
- 中文规则只展示中文标识，例如 `无限连带责任表述`、`自动续约条款`。
- 英文规则只展示英文标识，例如 `CUAD-DOCUMENT-NAME`、`CUAD-PARTIES`。
- 后端 API、审计日志、评估样本和真实样本的 `expected_rule_ids` 仍使用稳定内部 ID，例如 `R-PATTERN-UNLIMITED-LIABILITY`、`R-CUAD-DOCUMENT-NAME`。
- 前端在选择期望命中规则时展示 `display_id`，但提交给后端的仍是内部 `id`，避免破坏历史报告和评估数据。

### 合同类型分类

规则库支持按合同类型分类查看：

- `GET /rules` 返回 `contract_types`、`exclude_contract_types` 和 `applicable_contract_types`。
- `contract_types` 为空表示通用规则；存在值表示仅适用于这些合同类型。
- `exclude_contract_types` 用于从通用规则中排除特定合同类型。
- `applicable_contract_types` 是后端计算后的实际适用分类，前端规则库管理按该字段显示每个合同类型下会执行的规则数量。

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
- `POST /report/{report_id}/findings`（人工补充发现）
- `PATCH /report/{report_id}/finding/{finding_id}`（更新复核状态）
- `PATCH /report/{report_id}/clause/{clause_id}`（在线修改条款）

人工复核状态使用固定枚举：

```json
{
  "status": "pending | confirmed | dismissed | resolved"
}
```

- `pending`：待复核
- `confirmed`：已确认属实
- `dismissed`：已忽略 / 误报
- `resolved`：已修改 / 已处理

规则：

- `GET /contract-types`
- `GET /rules`
- `PATCH /rules/{rule_id}`（运行时启停或编辑，不写回 YAML）
- `DELETE /rules/{rule_id}`（删除运行时规则，不写回 YAML）
- `POST /rules/test`
- `GET /rules/versions`
- `POST /rules/versions`
- `GET /rules/versions/latest-diff`（最新版本与上一版本差异）
- `DELETE /rules/versions/{version_id}`
- `POST /rules/versions/{version_id}/rollback`

评估与真实样本：

- `GET /evaluation/summary`
- `POST /evaluation/real-samples`
- `GET /evaluation/real-samples`
- `PATCH /evaluation/real-samples/{sample_id}`
- `DELETE /evaluation/real-samples/{sample_id}`
- `GET /evaluation/real-samples/summary`

人工反馈与规则候选：

- `GET /feedback/summary`
- `GET /feedback/rule-improvements`
- `POST /feedback/rule-improvements/{rule_id}/real-sample`（反馈转真实样本）
- `POST /feedback/rule-improvements/{rule_id}/rule-candidate`（反馈转规则候选）
- `GET /feedback/rule-candidates`（默认只返回 `open` 待评审队列）
- `POST /feedback/rule-candidates/{candidate_id}/accept`（采纳并写回规则、保存版本）
- `POST /feedback/rule-candidates/{candidate_id}/reject`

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

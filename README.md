# 合同智能审查 Agent (Contract Review Agent)

拖入一份商务合同 → 自动输出一份带风险标注的审查报告。

法务审一份合同要 40 分钟；本 Agent 3 分钟给出初审：逐条风险、缺失条款、依据来源、修改建议。

## 核心能力

- **文档解析**：PDF / DOCX → 条款切分
- **规则引擎**：YAML 可配置规则库，逐条命中并定位到具体条款
  - 匹配前统一规范化（全角→半角、中文数字/分数解析），识别「万分之五」「百分之八」「２０％」「九十日」等真实合同写法
  - 别名宏 `${PARTY}` 覆盖甲乙方/出租承租/委托受托等称谓，避免写死漏检
  - `contract_types` / `exclude_contract_types` / `none_of` 按合同类型路由与排除，压制上下文盲区误报
- **合同类型识别**：加权评分（文件名点题词加权），26 类合同专属识别
- **LLM 审查**：DeepSeek 逐条判风险等级 + 依据 + 修改建议（结构化输出 + 校验重试）
- **缺失条款检测**：通用商务合同必备条款清单，该有却没有 → 标记缺失
- **风险分级**：高 / 中 / 低，可标记人工复核状态
- **全链路 Trace**：每步可追溯，报告可复现、可导出
- **生产化基础**：API key 鉴权、PostgreSQL 报告持久化、报告列表与重启恢复
- **平台化能力**：PostgreSQL 持久化、异步审查任务、审计日志、历史报告列表

## 架构

```
上传合同
  → 解析 (PDF/DOCX)
  → 条款切分
  → 规则引擎 (YAML 规则库，逐条命中)
  → LLM 审查 (每条款判风险 + 依据 + 建议，pydantic 强约束 + 校验重试)
  → 缺失条款检测 (必备条款清单)
  → 风险分级汇总
  → PostgreSQL 持久化 (DATABASE_URL)
  → 结构化报告 (原文定位 + 人工复核标记 + trace)
```

## 项目结构

```
app/
  models.py       # pydantic 数据模型
  parser.py       # 文档解析与条款切分
  rule_engine.py  # YAML 规则库执行
  llm_reviewer.py # DeepSeek 结构化审查
  agent.py        # Agent 编排器
  api.py          # FastAPI 接口
  report_pdf.py   # PDF 报告导出
  ui_logic.py     # 旧 Streamlit 可测试纯逻辑
rules/            # YAML 规则库
samples/          # 样本合同
eval/             # 离线评估与冒烟脚本
docs/             # 功能规格
frontend/         # Vue 3 + Vite 前端
streamlit_app.py  # 旧版 Streamlit 前端(备用)
tests/            # 单元测试
```

## 快速开始

```bash
# 1. 创建环境
conda create -n contract-agent python=3.12 -y
conda activate contract-agent
pip install -r requirements.txt

# 2. 启动 PostgreSQL
docker compose up -d postgres

# 3. 配置 API Key / 数据库
cp .env.example .env
# 编辑 .env，填入 DEEPSEEK_API_KEY
# 生产环境建议同时设置 APP_API_KEY 和 DATABASE_URL

# 4. 启动 API
uvicorn app.api:app --host 127.0.0.1 --port 18080

# 5. 启动 Vue 前端 (另开终端)
cd frontend
npm run dev
```

Vue 默认运行在 http://127.0.0.1:5173。首次打开后可在左侧配置：

- API: `http://127.0.0.1:18080`
- API Key: 与 `.env` 中 `APP_API_KEY` 一致；留空则不传。

旧版 Streamlit 前端仍保留为备用：

```bash
set API_BASE=http://127.0.0.1:18080
# 如果 API 设置了 APP_API_KEY，前端也要设置同一个值
set APP_API_KEY=replace-with-a-long-random-secret
streamlit run streamlit_app.py --server.address 127.0.0.1 --server.port 18501
```

默认代码会读取 `API_BASE`，未设置时回落到 `http://127.0.0.1:8000`。如果本机 8000/8010 被 Windows 端口策略拒绝绑定，可直接使用上面的高位端口：

- API: http://127.0.0.1:18080
- Streamlit: http://127.0.0.1:18501

## 验证

```bash
# 单元测试
python -m pytest -q

# 离线规则评估(不依赖 API key)
python -m eval.run_eval

# 规则匹配诊断(把规则引擎跑在真实合同上,量化命中/漏检/误报)
python -m eval.diagnose_rules

# CUAD 原生格式评估
python -m eval.cuad_eval data/external/cuad/CUAD_v1.json

# 端到端冒烟(有 API key 时会实际调用 DeepSeek)
python -m eval.smoke_e2e

# Vue 前端
cd frontend
npm run test
npm run build
```

## 生产化

详见 [docs/production.md](docs/production.md)。当前生产级基础能力包括：

- `APP_API_KEY` 可选鉴权：本地留空，生产启用。
- `DATABASE_URL` PostgreSQL 持久化：服务重启后可通过报告 ID 恢复。
- `GET /reports` 报告列表：Vue 前端已接入历史报告。
- `POST /review-jobs` 后台审查任务：避免长合同阻塞同步请求。
- `GET /audit-logs` 审计日志：记录报告查看、下载、状态更新等动作。
- `data/reports/` 默认忽略，避免真实合同内容进入版本管理。

## 技术栈

- **LLM**: DeepSeek API
- **框架**: FastAPI + Streamlit
- **解析**: pdfplumber / python-docx
- **数据约束**: pydantic v2
- **规则**: YAML 规则库

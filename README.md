# 合同智能审查 Agent

面向中文商务合同的本地/私有化初审与规则迭代工具。上传 PDF、DOCX 或 TXT 合同后，系统会解析正文、切分条款、识别合同类型，并按审查视角执行规则库与可选 LLM 语义审查，生成带原文定位、问题说明、处理建议、整改建议、依据和人工复核状态的审查报告。

## 核心能力

- 中文规则库管理：按语言、通用/专属和合同类型管理规则，支持启停、编辑、删除、版本保存、版本对比和回滚。
- 甲乙方双视角：中立、甲方、乙方作为审查流程输入，影响规则命中、LLM 提示词、风险评分和整改建议文本。
- 审查工作台：合同原文左侧展示，命中发现动态出现在对应条款下方并默认收起；未关联发现保留在右侧补充发现区域。
- 人工复核闭环：支持确认、忽略、处理、修改合同条款、人工补充机器漏识别风险。
- 受治理规则迭代：人工反馈可转为真实样本或规则候选；候选必须经过隔离评估、质量门禁、审批晋级或人工驳回，并支持事务化回滚。
- 真实样本验证：登记脱敏合同片段，配置期望命中和禁止命中规则，实时观察召回、漏报和违规命中；规则选择器默认折叠，并支持按名称、标识、稳定 ID、依据和风险等级搜索。
- 报告归档：进入归档页面时自动读取最新持久化报告，支持手动刷新、打开复核、PDF 导出和两步确认删除。
- 覆盖矩阵：基于当前规则、真实样本和人工反馈动态计算风险主题覆盖状态。
- 持久化：报告、后台任务、审计日志、评估样本、规则候选、迭代事件和规则运行时状态可落 PostgreSQL；无数据库时可使用本地 JSON 单进程审查模式，但不能执行治理迭代。

## 审查流程

```text
上传合同
  -> 文本解析
  -> 条款切分
  -> 合同类型识别
  -> 角色画像加载
  -> 中文规则检测
  -> LLM 语义审查
  -> 去重合并与角色化评分
  -> 报告持久化
  -> 人工复核与规则迭代
```

## 项目结构

```text
app/
  api.py                 FastAPI 入口和路由挂载
  worker.py              持久化后台审查任务 worker 入口
  routers/               reports / jobs / rules / evaluation / iterations / system 路由
  services/              报告、规则、反馈与自主迭代用例层
  agent.py               审查流程编排
  rule_engine.py         规则加载、匹配、编辑和版本入口
  rule_version_store.py  规则版本快照与差异
  contract_taxonomy.py   中文合同类型 taxonomy 与识别
  review_roles.py        中立/甲方/乙方角色画像
  llm_reviewer.py        LLM 条款审查与并发调用
frontend/
  src/                   Vue 前端工作台
rules/
  general_commercial/    中文运行时规则库
tests/
  fixtures/contracts/real/ 真实中文合同样本
docs/
  production.md
  spec_layered_decoupling.md
  spec_frontend_navigation_and_real_sample_picker.md
```

## 快速启动

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
npm.cmd install --prefix frontend
```

可复现部署(锁定到经过全量测试验证的精确版本):

```powershell
pip install -r requirements.lock.txt
```

启动后端：

```powershell
python -m uvicorn app.api:app --host 127.0.0.1 --port 18080
```

启动前端：

```powershell
npm.cmd run dev --prefix frontend -- --host 127.0.0.1 --port 5173
```

访问 `http://127.0.0.1:5173/`。

## 常用配置

```env
DEEPSEEK_API_KEY=
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
LLM_MAX_CONCURRENCY=8
LLM_CACHE_MAX_ENTRIES=1024
AGENT_CACHE_MAX_TENANTS=128
LLM_TENANT_POLICIES_JSON={}
APP_ENVIRONMENT=development
APP_API_KEY=
APP_API_CREDENTIALS_JSON=[]
CORS_ALLOW_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
TRUSTED_HOSTS=localhost,127.0.0.1,testserver
MAX_UPLOAD_MB=10
JOB_LEASE_SECONDS=300
JOB_RUN_INLINE=true
JOB_MAX_ATTEMPTS=3
JOB_RETRY_BASE_SECONDS=5
JOB_RETRY_MAX_SECONDS=300
ITERATION_AUTO_PROMOTE_ENABLED=false
DATABASE_POOL_MIN_SIZE=1
DATABASE_POOL_MAX_SIZE=10
DATABASE_URL=
REPORT_STORE_DIR=data/reports
```

未配置 `DEEPSEEK_API_KEY` 时，系统仍可运行中文规则审查。
开发环境配置 API key 后默认允许外部模型处理原文；生产环境默认拒绝，必须在
`LLM_TENANT_POLICIES_JSON` 中按租户显式设置 `allow_raw`。例如：

```env
LLM_TENANT_POLICIES_JSON={"tenant-a":"allow_raw","tenant-b":"deny"}
```

该策略只支持 `allow_raw` 和 `deny`，避免把不完整脱敏文本误当成原合同进行语义审查。
`AGENT_CACHE_MAX_TENANTS` 限制单进程保留的非默认租户 Agent 数量，超过上限按 LRU 回收。
本地开发默认使用 `JOB_RUN_INLINE=true`，由 API 进程的后台任务执行队列。生产部署推荐设置 `JOB_RUN_INLINE=false`，让 API 只持久化入队，并单独启动 worker：

```powershell
python -m app.worker
```

`WORKER_TENANT_IDS` 控制独立 worker 可轮询的租户，默认仅为 `default`；多个租户使用逗号
分隔。`python -m app.worker --once` 可为每个配置租户领取并执行一批任务后退出；`--limit`
是每租户单轮上限，`--poll-seconds` 控制轮询间隔。API 与 worker 必须连接同一 PostgreSQL
存储，并能访问同一个 `REPORT_STORE_DIR/job_payloads/<tenant_id>` 任务载荷目录；旧版平铺
载荷路径仍可读取。

生产部署还必须设置 `APP_ENVIRONMENT=production`、非空 `APP_API_KEY`、明确的 `CORS_ALLOW_ORIGINS` 和 `TRUSTED_HOSTS`；完整说明见 `docs/production.md`。

## 可靠性与安全约定

- 后台任务领取后带有 worker 所有权和租约。可重试异常按指数退避重新排队，达到最大次数后进入 dead_letter；死信任务可人工重新入队。创建任务支持 Idempotency-Key，网络超时后重复提交不会创建重复任务。
- PostgreSQL schema 由 Alembic 管理。部署或升级代码后先执行 python -m alembic upgrade head；应用使用有上限的连接池并拒绝未迁移的 schema。
- 上传只接受 PDF、DOCX 和 TXT，并按 `MAX_UPLOAD_MB` 以 1 MiB 分块限流；PDF/DOCX 会校验实际文件签名，DOCX 还会校验必要 ZIP 条目和解压体积，明显二进制 TXT 会被拒绝。
- 新报告使用 schema `1.3`，同时保留不可变内容哈希、规则执行 snapshot/revision/artifact 身份以及机器可判定的流水线完整性。加载旧报告时继续兼容 schema `1.1/1.2`，并将无法证明执行完整性的历史结果标记为 `legacy_unknown`。
- 前端 API Key 仅保存在当前标签页会话的 `sessionStorage` 中，关闭标签页后失效；升级时会删除旧版写入 `localStorage` 的 API Key。
- 前端全局错误受导航作用域保护：切换菜单会清除当前错误，旧页面迟到的异步失败不会覆盖新页面；进入报告归档时会自动刷新，重复点击当前归档菜单不会重复请求。
- PDF 下载优先使用二进制端点；浏览器扩展拦截二进制响应时，前端自动回退到受同一 API Key 保护的 `/report/{report_id}/pdf-data` JSON/Base64 端点，并校验长度和 PDF 魔数后恢复 Blob。

## 规则迭代建议流程

1. 上传合同并选择审查视角。
2. 人工审计审查发现，确认风险、忽略误报或标记已处理。
3. 对机器漏识别风险使用“补充发现”登记。
4. 将确认后的人工反馈转为真实样本或规则候选。
5. 在真实样本验证中配置期望命中和禁止命中。
6. 刷新覆盖矩阵，查看漏报、违规命中和高优先级主题。
7. 在“迭代控制台”以 shadow 或 manual 模式创建迭代，查看基线/候选指标和逐项质量门禁。
8. manual 迭代通过门禁后由有权限的审批者晋级；旧候选 accept 接口固定拒绝直接修改生产 runtime。
9. 观察晋级版本；出现回归时从控制台生成新回滚版本并恢复基线快照。

系统也可通过 `POST /iterations/autonomous-cycle` 从高优先级已裁决反馈生成去重候选并运行 shadow。auto 默认关闭；只有显式设置 `ITERATION_AUTO_PROMOTE_ENABLED=true` 才允许请求 auto。auto 会自动完成隔离评估，但仍须由不同于提议者的审批主体对评估 artifact 审批后才能晋级。

## 测试

```powershell
python -m pytest -q
npm.cmd run test --prefix frontend -- --run
npm.cmd run build --prefix frontend
python -m compileall app
```

浏览器用户模拟测试还应覆盖：

1. 后端新增报告后，从其他页面进入“报告归档”无需点击刷新即可看到最新数量。
2. 在一个页面发起最终失败的异步请求后立即切页，新页面不出现旧请求的错误提示。
3. “真实样本验证”初始不展开两组完整规则；输入搜索词后两组自动展开，并只显示匹配规则。

使用 Codex Chrome 扩展自动化上传本地文件时，必须在扩展详情中启用
`Allow access to file URLs`。未启用时文件选择器会被扩展拒绝，这不表示应用上传接口失败。
同样，扩展可能以 `ERR_BLOCKED_BY_CLIENT` 阻止本地 PDF 导航或 Blob 下载；应同时验证
`GET /report/{report_id}/pdf` 的 HTTP 状态、`Content-Type: application/pdf` 和响应字节，并在
普通 Chrome 中完成人工下载复核。

本地 maker-checker 可在 gitignored `.env` 中配置两个不同 actor 的
`APP_API_CREDENTIALS_JSON` 凭证。当前合同驱动迭代示例见
`docs/iteration_payment_penalty_20260711.md`；明文本地 Key 只保存在 `.env`，不得复制到提交、
日志、规则 artifact 或审计详情。

## 当前产品边界

- 当前主线是中文合同规则审查与规则迭代。
- 不维护英文确定性规则库。
- 不接入外部英文合同数据集作为运行时能力。
- API 中的历史 `span_extraction` 字段仅为兼容旧任务格式，后端不会执行外部证据抽取。

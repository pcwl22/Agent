# 规格：生产平台化升级

状态：已完成

目标：把当前合同审查 Agent 从“可部署生产骨架”升级为更接近生产平台的版本，覆盖数据库持久化、异步任务、审计日志、规则模块化、评估扩展、前端历史/任务视图与 LLM 稳定性。

## 1. 范围

### 做

1. PostgreSQL 持久化：
   - 通过 `DATABASE_URL` 连接 PostgreSQL。
   - 保存报告 JSONB。
   - 支持报告列表、按 ID 获取、复核状态更新。
   - API 默认使用 PostgreSQL store；本地未配置时可显式降级为 JSON store。

2. 异步审查任务：
   - `POST /review-jobs` 创建任务，立即返回 `job_id`。
   - 后台执行审查，状态从 `queued/running/succeeded/failed` 流转。
   - `GET /review-jobs/{job_id}` 查询任务状态和关联 `report_id`。

3. 审计日志：
   - 记录报告创建、查看、下载 PDF、复核状态更新、任务创建/完成/失败。
   - `GET /audit-logs` 返回最近审计事件。

4. 权限与安全：
   - 已有 `APP_API_KEY` 继续生效。
   - 审计事件记录 action、resource_type、resource_id、created_at、detail。

5. 规则模块化：
   - 支持从单个 YAML 文件或目录加载规则。
   - 目录模式合并多个 `*.yaml` 文件规则。

6. 评估扩展：
   - 增加更多样本，覆盖拆分规则目录后的规则加载。

7. 前端增强：
   - Streamlit 支持历史报告列表。
   - 支持异步任务提交和任务状态展示。

8. LLM 稳定性：
   - 增加条款级缓存，避免同一条款重复调用模型。
   - 调用失败继续降级，不影响规则报告。

### 不做

- 完整多用户账号体系。
- 复杂权限矩阵。
- 正式 React 前端。

## 2. 数据模型

### ReviewJob

```python
job_id: str
status: queued | running | succeeded | failed
filename: str
report_id: str | None
error: str | None
created_at: datetime
updated_at: datetime
```

### AuditLogEntry

```python
id: int | None
action: str
resource_type: str
resource_id: str
detail: dict
created_at: datetime
```

## 3. API 契约

```http
POST /review-jobs
  multipart file
  200 -> ReviewJob

GET /review-jobs/{job_id}
  200 -> ReviewJob
  404 -> 不存在

GET /audit-logs?limit=50
  200 -> list[AuditLogEntry]
```

已有接口保持兼容：

- `POST /review`
- `GET /reports`
- `GET /report/{report_id}`
- `GET /report/{report_id}/pdf`
- `PATCH /report/{report_id}/finding/{finding_id}`

## 4. 验收标准

| # | 验收点 |
|---|--------|
| C1 | PostgreSQL store 可保存/读取/列表报告 |
| C2 | 清空内存后 API 可从 PostgreSQL 恢复报告 |
| C3 | 更新复核状态后持久化生效 |
| C4 | 创建审查任务返回 job_id，任务最终成功并产生 report_id |
| C5 | 审查失败任务进入 failed 并记录 error |
| C6 | 审计日志记录报告创建、查看、PDF 下载、复核更新 |
| C7 | API key 鉴权继续保护新接口 |
| C8 | 规则引擎可从目录加载多个 YAML 并合并规则 |
| C9 | LLM 缓存对相同条款复用结果 |
| C10 | 提供 Docker Compose 和 `TEST_DATABASE_URL` 集成验证路径 |
| C11 | 全量 pytest、eval.run_eval、smoke_e2e 通过 |

# 生产化说明

状态：已完成生产级基础骨架

## 1. 配置

复制 `.env.example` 为 `.env`，至少配置：

```bash
DEEPSEEK_API_KEY=sk-...
DATABASE_URL=postgresql://contract_agent:contract_agent@127.0.0.1:5432/contract_agent
APP_API_KEY=replace-with-a-long-random-secret
```

`APP_API_KEY` 留空时关闭鉴权，适合本地演示；设置后，除 `/health` 外的报告与审查接口都需要认证。

## 2. 启动 PostgreSQL

```powershell
docker compose up -d postgres
```

本项目使用 `psycopg` 连接 PostgreSQL，API 启动时会自动创建所需表：

- `reports`
- `review_jobs`
- `audit_logs`

## 3. 启动应用

Windows PowerShell：

```powershell
$env:API_BASE="http://127.0.0.1:18080"
$env:APP_API_KEY="replace-with-a-long-random-secret"
python -m uvicorn app.api:app --host 127.0.0.1 --port 18080
cd frontend
npm run dev
```

如果端口 `8000/8010` 被 Windows 端口策略拒绝，使用 `18080/18501`。

Vue 前端默认运行在 `http://127.0.0.1:5173`。旧版 Streamlit 前端仍可作为备用：

```powershell
$env:API_BASE="http://127.0.0.1:18080"
$env:APP_API_KEY="replace-with-a-long-random-secret"
python -m streamlit run streamlit_app.py --server.address 127.0.0.1 --server.port 18501
```

## 4. 权限体系

启用 `APP_API_KEY` 后，客户端必须提供任一方式：

```http
X-API-Key: replace-with-a-long-random-secret
Authorization: Bearer replace-with-a-long-random-secret
```

受保护接口：

- `POST /review`
- `GET /reports`
- `GET /report/{report_id}`
- `GET /report/{report_id}/pdf`
- `PATCH /report/{report_id}/finding/{finding_id}`

公开接口：

- `GET /health`

## 5. 持久化

报告、异步任务和审计日志写入 PostgreSQL。`reports.payload` 使用 JSONB 保存完整 `ReviewReport`，便于快速迭代 schema。

未设置 `DATABASE_URL` 时，API 会降级使用本地 JSON store，适合临时演示；生产部署必须设置 PostgreSQL。

## 6. 验证

```bash
python -m pytest -q
python -m eval.run_eval
python -m eval.smoke_e2e
cd frontend
npm run test
npm run build
```

运行 PostgreSQL 集成测试：

```powershell
$env:TEST_DATABASE_URL="postgresql://contract_agent:contract_agent@127.0.0.1:5432/contract_agent"
python -m pytest tests/test_platform_upgrade.py -q
```

当前测试覆盖：

- PDF 导出
- Streamlit 纯逻辑
- API key 鉴权
- PostgreSQL 报告持久化
- API 从 PostgreSQL 恢复报告
- 异步审查任务
- 审计日志

## 7. 尚未包含的企业能力

当前是可部署的生产基础骨架，但还不是完整企业平台。后续建议：

- 多租户与用户级权限
- 数据库迁移脚本(Alembic)
- 分布式异步任务队列(Celery/RQ)
- 报告留存策略与脱敏
- 审计日志与管理员后台
- HTTPS、反向代理、速率限制

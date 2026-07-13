# 规格：后端分层解耦

目标：让 FastAPI 路由、业务编排、领域规则和持久化边界清晰分离，降低后续规则迭代、人工反馈沉淀、报告修改和存储替换的改动成本。

## 分层约束

### API Router 层

- 只负责 HTTP 协议细节：路径、参数、表单、上传文件、依赖注入、响应模型。
- 不直接拼装复杂领域对象，不直接遍历报告修改业务状态。
- 允许把 service 层异常转换为 HTTP 状态码。

### Service 层

- 承载应用用例：报告审查、报告归档、人工补充发现、规则管理、真实样本、反馈沉淀、规则候选决策。
- 输入为已解析的 Python 对象或 Pydantic DTO，输出为领域模型或 schema。
- 可以调用 store、agent、rule_engine、evaluation helper、audit helper。
- 不依赖 FastAPI 的 `Depends`、`UploadFile`、`APIRouter`。

### Domain 层

- `models.py`、`rule_engine.py`、`review_roles.py`、`contract_taxonomy.py` 等保持领域逻辑，不感知 HTTP。
- 规则引擎负责确定性匹配和运行时规则状态，不负责 API 鉴权、前端展示布局或报告归档。

### Persistence 层

- `storage.py`、`postgres_store.py` 和 `rule_version_store.py` 提供持久化接口。
- 上层通过 store 方法访问报告、任务和审计日志，不直接关心 JSON/PostgreSQL 细节。

## TDD 验收点

- Service 单元测试可以不启动 FastAPI 直接覆盖报告状态修改、人工发现、规则测试和反馈沉淀。
- 既有 API 测试继续通过，证明路由拆薄不改变对外行为。
- 路由文件中不再保留大段业务 helper；核心业务 helper 应迁移到 service 模块。


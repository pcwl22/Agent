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

---

## 实现状态（2026-10-26）

本轮把上面三条约束落到了代码结构上，行为未变（完整测试 1,658 → 重构后全绿）。

### 依赖方向

```text
routers/          只做 HTTP：参数、鉴权、状态码映射
  ↓
services/         用例编排；不 import fastapi，不 import 具体适配器
  ↓
ports/            与适配器无关的异常（StoreError / AuditWriteError）与 Protocol
  ↑
repositories/     PostgreSQL 适配器实现（按聚合拆分）
```

### 具体改动

| 位置 | 之前 | 现在 |
| --- | --- | --- |
| `app/api_helpers.py` | 182 行，含 `FastAPI` 导入；7 个 service import 它 | 只保留 HTTP 语义的 `store_name` / `get_report_or_404` |
| `app/services/store_access.py` | 不存在 | 审计与报告/任务访问器，服务层专用，不 import FastAPI |
| `app/ports/` | 不存在 | `errors.py`（StoreError/AuditWriteError/RuleStateConflict）+ `store.py`（7 个 Protocol） |
| `app/postgres_store.py` | 3,472 行、131 个方法 | 37 行门面，按聚合组合 mixin |
| `app/repositories/postgres/` | 无 | `base / contracts / auth / reports / jobs / samples / rules / evaluation / iterations / canary / audit / rows` |

- 路由与服务不再从 `app.postgres_store` 导入异常，改为 `app.ports.errors`；旧路径保留别名以兼容既有测试。
- `PostgresStore` 的公开方法集合经脚本逐项比对，迁移前后完全一致（`__init__`/`__del__` 除外）。

### 约束的自动化检查

- `tests/test_store_ports.py`：`PostgresStore` 必须满足 `TenantStore`、`VerifiableAuditStore`、`PagedReportStore`、`WorkQueueStore`、`RuleStore`；`JsonReportStore` / `InMemoryStore` 必须满足 `ReportStore`、`AuditStore`、`WorkQueueStore`；另有一个"故意不完整"的假 store 用于证明检查非空转。
- 越层 import 目前**没有**自动化门禁（ruff 不做分层检查）。本轮靠代码评审与 grep 校验，后续若要强约束，可引入 `import-linter` 或一条 CI 断言脚本。

### 仍未覆盖

1. Service 函数签名仍是 `store: Any`：协议已存在并有契约测试，但没有 mypy 强制，所以注解迁移只做了文档价值最大的一部分，未做全量替换。
2. `app/services/*.py` 里仍有 `get_store()` 服务定位（通过 `store_access` 兜底），理想形态是由组合根显式注入。
3. 路由层对 `app.api_helpers` 的依赖仍在（`store_name`、`get_report_or_404`），它们属于 HTTP 语义，可接受。



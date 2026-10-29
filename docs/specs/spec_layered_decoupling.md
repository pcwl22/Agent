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
- 不导入 HTTP 装配模块 `app.dependencies`；兼容入口需要默认资源时使用 `app.runtime`。

### Runtime 装配层（2026-10-28）

- `app/runtime.py` 管理 Store 工厂、进程单例、租户 Agent 缓存和测试覆盖状态，供服务、Worker 和离线评估共用。
- `app/dependencies.py` 负责认证身份到租户资源的 HTTP 绑定，并以同一函数对象导出公共工厂，保持 FastAPI `dependency_overrides` 的身份匹配。
- 测试通过 `set_store_override` / `set_agent_override` 注入资源，避免修改私有单例变量。
- 报告、任务、规则、迭代、灰度、反馈、真实样本和基线修复服务使用 `StoreWithViews`；需要规则引擎的治理用例使用 `RuleEngineOwner`，身份使用 `ActorContext`。默认 mypy 覆盖这些服务与 runtime。

### Domain 层

- `models.py`、`rule_engine.py`、`review_roles.py`、`contract_taxonomy.py` 等保持领域逻辑，不感知 HTTP。
- 规则引擎负责确定性匹配和运行时规则状态，不负责 API 鉴权、前端展示布局或报告归档。
- `app/review/` 承接文档、条款、风险和报告阶段实现，依赖 `ReviewContext` 能力协议；`app/agent.py` 负责图装配、审查入口与任务恢复。
- 阶段实现不得反向导入 `app.agent`、`app.runtime` 或 HTTP 装配模块；`ContractState` 保留 checkpoint 字段名，核心内容使用明确的领域类型。

### Persistence 层

- `storage.py` 保留 JSON/内存存储的兼容导出，实际实现在 `repositories/local/`；`postgres_store.py` 组合 PostgreSQL 聚合仓储，`rule_version_store.py` 管理本地规则版本。
- 上层通过 store 方法访问报告、任务和审计日志，不直接关心 JSON/PostgreSQL 细节。
- services、routers 与 ports 不得直接导入 `app.repositories` 内的具体适配器，运行资源装配通过 `app.runtime` 选择实现。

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
- `tests/test_layer_boundaries.py`：静态 import 检查（服务层不得 import FastAPI / `api_helpers` / 具体适配器，路由层不得 import 适配器），外加"只能通过聚合视图访问 store"的语法检查。
- `tests/test_store_views.py`：聚合注册表必须与 `app/repositories/postgres/*.py` 的公开方法逐一对齐，且覆盖 `PostgresStore` 的全部公开方法。

## 聚合视图（2026-10-26 第二轮）

门面类从 3,472 行降到 37 行后，服务的**接口面**仍是 131 个方法。第二轮把服务与路由的访问收窄到按聚合的视图：

```python
store.views.reports.save_report(report)  # 只暴露 reports 聚合的 13 个方法
store.views.jobs.claim_jobs(...)         # 只暴露 jobs 聚合的 25 个方法
store.views.reports.save_job(...)        # AttributeError（不属于该聚合）
```

- `app/ports/views.py` 定义 `AGGREGATE_METHODS`（10 个聚合 → 110 个公开方法）与 `AggregateView`；视图委托给同一个适配器实例，租户绑定、连接池、事务语义不变。
- 三个适配器（`PostgresStore`、`JsonReportStore`、`InMemoryStore`）在初始化时挂载 `views` 命名空间（避免与适配器自身的 `reports`/`jobs` 数据字段冲突），因此服务无需关心后端类型。
- 116 处 `store.<method>(...)` 调用点机械迁移到 `store.views.<aggregate>.<method>(...)`；`getattr(store, "...")` 的能力探测同步改为探测聚合视图。
- 越界访问会立即 `AttributeError`，并由静态测试在 CI 前拦下，而不是"能跑但耦合"。

### 门面已关闭（同日第三轮）

适配器上的聚合方法全部改为私有（`_save_report` 等 110 个），`PostgresStore` 的公开面只剩 `for_tenant`、`close` 和初始化时挂载的 `views`：

```python
store.for_tenant("t1")                    # 允许
store.views.reports.save_report(report)   # 允许
store.save_report(report)                 # AttributeError：门面已关闭
```

- 110 个方法在 `app/repositories/postgres/*` 与 `app/storage.py` 中统一加 `_` 前缀，包内 `self.<method>` 引用同步更新。
- `AggregateView` 优先解析私有实现；测试替身若在自身类里覆盖了公开方法则优先使用覆盖版本（`owner_cls.__dict__`），否则回退到公开名，保证既有假 store 不被破坏。
- `StoreViews` 在构造时缓存每个聚合的视图对象，`store.views.reports` 是稳定标识，测试可以替换其方法。
- 430 处测试/脚本调用点与 3 处生产代码（`agents/base.py`、`iterations._require_autonomous_store`、`review_jobs` 的死信删除）改为走视图。

### 仍未覆盖

1. 治理主链的 Store、Agent 和 Actor 已纳入 mypy；持久化载荷与部分外围服务仍使用动态字典。反馈统计、证据与 Canary 观测已有明确结构，后续按业务边界逐步收紧其余载荷。
2. `app/services/*.py` 里仍有 `get_store()` 服务定位（通过 `store_access` 兜底），理想形态是由组合根显式注入。
3. 路由层对 `app.api_helpers` 的依赖仍在（`store_name`、`get_report_or_404`），它们属于 HTTP 语义，可接受。



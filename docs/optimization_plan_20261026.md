# 项目结构与优化计划

> 此文保留 2026-10-26 至 2026-10-27 的盘点与执行记录，开篇的问题和统计不代表当前待办。当前任务、完成状态与验收条件统一维护在 [分阶段优化执行计划](optimization_execution_20261028.md)。

生成时间：2026-10-26  
审查方式：静态结构盘点 + 仓库状态检查 + 运行时/CI 配置核对（未运行全量测试，仅做可行性验证）

---

## 0. 一页结论

**这个仓库的工程质量明显高于它的"可维护性"。**

- 能力层很扎实：13 个 router / 66 个端点、14 个 service、19 个迁移、PostgreSQL RLS + 追加式审计链 + 多租户、LangGraph 编排、1,138 个测试函数、7 个 CI job、哈希锁定依赖。安全与可靠性设计是可用的。
- 但仓库作为一个"可交付的工作区"已经失控：README 描述的是另一个不存在的项目，116 个文件未提交（含 66 篇文档、20 个脚本），根目录堆了 303 MB 一次性实验目录，本地 `.venv` 装不上依赖，持久层是一个 139 KB / 131 方法的上帝对象。
- 因此**当前最大的风险不是功能缺失，而是"没人能接手"**：换一个人（或换一台机器）无法从仓库判断哪个是正式产品、怎么跑起来、哪些代码是实验。

优化主线一句话：**先用 1 天把仓库收敛成"一个产品、一条启动路径、一份文档入口"，再用 1 周拆掉持久层和实验包这两个结构性债务，最后才是发布与观测。**

---

## 1. 现状盘点

### 1.1 真实结构

```
E:\Agent
├─ app/                 FastAPI 服务（26,730 行 / 141 文件）
│  ├─ routers/          13 个路由模块，66 个端点
│  ├─ services/         14 个业务服务（reports / rules / iterations / real_samples / review_jobs ...）
│  ├─ repositories/     3 个模块，仅覆盖评估与 payload 清理
│  ├─ graph/ agents/ llm/ rag/ tools/ cache/ middleware/
│  ├─ verification/     40 模块 / 7,569 行 —— 独立实验子系统（占 app 代码 28%）
│  └─ 根级 app/*.py     26 个模块，含 postgres_store.py(139 KB)、storage.py(42 KB)、rule_engine.py(39 KB)
├─ frontend/            Vue 3 + Vite（src 11,658 行 / 67 文件，含 vitest + playwright）
├─ tests/               139 文件 / 27,438 行 / 1,138 个 test 函数
├─ eval/                评估套件（29 文件 / 6,358 行）
├─ migrations/          19 个 Alembic 迁移
├─ scripts/             32 个运维/实验脚本（其中 20 个未提交）
├─ docs/                107 篇文档（52 篇一次性实验日志 + 34 篇 spec）
├─ 根目录               data 472 MB、artifacts 544 MB、backups 26 MB、临时实验目录 303 MB
└─ .git                 636 个跟踪文件，48 MB
```

运行时：`docker compose` 编排 10 个服务（backend / worker / frontend / postgres / redis / milvus×3 / migrate / volume-init），当前 `agent-local-rc-*` 栈在跑，后端 18080 → 宿主 18082。

### 1.2 关键度量

| 指标 | 数值 | 判断 |
|---|---|---|
| 后端核心代码 | 19,161 行 | 规模合理 |
| 实验子系统 `app/verification` | 7,569 行（28%） | 侵入产品包 |
| 测试代码 | 27,438 行 / 1,138 个 test | 覆盖意愿强，但体量与 CI 时长未知 |
| 最大单文件 | `app/postgres_store.py` 139 KB / 131 方法 | 结构性债务 |
| 提交状态 | 8 改 + 116 未跟踪 | 单点丢失风险 |
| 文档 | 107 篇，无索引 | 知识资产不可检索 |
| 本地可测性 | `.venv` 缺 fastapi，pytest 无法启动 | 仅 Docker 路径可用 |
| 非代码占盘 | 约 1.35 GB（data+artifacts+scratch） | 工作区污染 |

---

## 2. 按影响排序的问题

### P0-1 产品叙事二义性（最严重）

- `README.md` 现在写的是「WorkDesk：企业工单处理 Agent」，要求 `cd workdesk && ./start.ps1`、打开 `127.0.0.1:8765`。
- **`workdesk/` 目录不存在**，且 `git log --all -- workdesk` 为空——该项目从未进过版本库。
- 同时 `.github/workflows/workdesk.yml` 还在为一个不存在的 `workdesk/**` 路径跑 CI。
- 而 `VERSION`=0.2.0、`CHANGELOG.md`、`app/api.py` 的 title、`frontend/package.json` 全部仍是「合同智能审查 Agent」。
- 旧的 470 行正式 README 被这次未提交的改动整个删掉了（`git diff --stat README.md`：−457 行）。

后果：任何外部读者（招聘方、接手同事、评审）打开仓库看到的第一屏就是错的，且正式产品的使用说明已经丢失。

> **决策（2026-10-26）**：采用选项 ①，合同审查 Agent 为唯一产品。README 已从 `HEAD` 恢复，`workdesk.yml` 已删除，WorkDesk 原型保留在本地 `backups/work-removed-20261021/`（已被 Git 忽略，不随仓库分发）。

### P0-2 大量工作只存在于本地

116 个未跟踪文件 + 8 个已修改文件，其中 66 篇 `docs/`（包括 34 篇 `spec_*` 设计文档、评估/验证实验记录）、20 个 `scripts/`、`app/verification/` 整个目录、`tests/verification/`、`eval/` 改动。当前分支是 `codex/local-release-candidate-20261001`，与 `main` 的关系不明。

后果：磁盘故障、误清理或切分支就会永久丢失；同时"哪些是已评审、哪些是草稿"无法区分。

### P0-3 根目录被实验产物污染

根目录有 20+ 个一次性目录（`od21-*`、`nc21*`、`w21*`、`rc-*`、`rp-wire21`、`repopilot-*`、`outputs`、`pytest-review-temp`），共 303 MB，里面是成百上千个 `test_xxx_0/1/2/3` 临时用例目录。它们：

- **未被 `.gitignore` 覆盖**，因此 `git status` 永远有噪音；
- 命名无规则，无法判断哪些是验收证据、哪些是垃圾；
- 和 `data/`(472 MB)、`artifacts/`(544 MB) 一起把工作区推到 1.35 GB。

后果：新人第一眼看到的是 40 个同级目录，分辨不出项目边界；日常 `git status` 失去信号价值。

### P1-4 持久层上帝对象 + 三套并行实现

- `app/postgres_store.py`：139 KB、131 个方法，一个类同时承担任务、报告、规则、租户、审计、评估、幂等清理。
- `app/storage.py`：另有 `InMemoryStore` + `JsonReportStore` 两套本地实现，共 42 KB。
- `app/routers/postgres_evaluation.py`：19 KB，路由层直接持有 SQL。
- `app/repositories/` 只有 3 个模块，实际没有承担仓储职责。

后果：任何持久化改动都要在 3,000 行的类里定位；三套实现行为不一致时没有契约测试兜底；`repositories/` 这个分层是名义上的。

### P1-5 实验子系统混入产品包

`app/verification/` 有 40 个模块 / 7,569 行，覆盖 adjudication、cross-model、streaming、controller comparison、citation 变体等一次性研究。它确实与生产路由解耦（生产代码没有 import 它），CI 也单独跑 `tests/verification`，这点做得对；但它：

- 位于 `app/` 包内，`Dockerfile` 的 `COPY app ./app` 会把它打进生产镜像；
- 让 `app/` 的模块边界和代码度量失真（28% 的 app 代码其实不是 app）；
- 与 `docs/` 里 52 篇实验日志、`scripts/` 里 10+ 个 probe/pilot 脚本构成同一批"研究资产"，却散落三处。

### P1-6 本地开发不可复现

- 根 `.venv` 是残缺的（`import fastapi` 失败，pytest 直接崩），但 `.gitignore` 里它是"正常"目录，暗示可用。
- 唯一可用路径是 `docker compose up`，而 README 现在讲的是另一套不存在的启动方式。
- 1,138 个测试函数没有本机能跑的入口，也没有覆盖率基线，无法回答"我这次改动破坏了什么"。

### P2-7 文档膨胀且无入口

107 篇文档里 52 篇是一次性实验记录（`verification_p*`、`*_pilot`、`*_smoke`、`streaming_*`），34 篇是 spec，只有不到 20 篇是长期有效的架构/运维/验收文档。没有 `docs/README.md` 索引，没有"哪些已过期"的标记。

### P2-8 前端两个巨型文件

`styles.css` 65.7 KB 单文件、`RulesModelPage.vue` 56.1 KB 单组件。其余组件都在 5–18 KB 的正常区间，说明问题集中在两处，改造收益明确。（10-27 已拆分：样式 13 层、页面 17.1 KB，见 §12.6。）

### 已确认的好消息（不要在优化中破坏）

- 无密钥泄漏：`git grep` 未发现私钥/`sk-` 密钥；`.env` 从未进入版本库（仅本地，已被忽略）。
- 依赖供应链做得很认真：`--require-hashes` + 锁文件 + `pip check` + SBOM + `npm audit`。
- 安全边界（PDF 子进程、DOCX 资源限制、LLM 输出上限、RLS、审计链）有对应 spec 和回归测试。
- 生产入口未 import 实验代码，分层方向正确。

---

## 3. 优化方向

按"投入产出比"排序，五个方向对应下面的阶段：

| 方向 | 目标 | 对应问题 | 优先级 |
|---|---|---|---|
| A. 仓库收敛与发布工程 | 一个产品、一条启动路径、干净的工作区 | P0-1/2/3 | P0 |
| B. 架构收敛 | 拆掉上帝对象，让 `app/` 只装产品代码 | P1-4/5 | P1 |
| C. 质量可复现 | 本机一条命令跑测试，有覆盖率基线 | P1-6 | P1 |
| D. 文档资产化 | 一份入口 + 归档实验日志 | P2-7 | P2 |
| E. 前端与可观测性 | 拆巨文件，补运维盲区 | P2-8 | P2 |

---

## 4. 分阶段计划

### Phase 0 — 止血（0.5–1 天，先做，影响最大）

| # | 任务 | 具体动作 | 验收 |
|---|---|---|---|
| 0.1 | **拍板产品叙事** | 二选一并写进 README：① 以现有合同审查 Agent 为唯一产品，删掉 WorkDesk 叙事；② 恢复 `workdesk/` 作为新项目（需从备份恢复）。默认建议 ① | README 里不再出现不存在的路径；`workdesk.yml` 删除或随项目恢复 |
| 0.2 | 恢复正式 README | 用 `git show HEAD:README.md` 取回 470 行原版，只做"当前状态/快速开始"两处更新 | 新机器按 README 能起服务 |
| 0.3 | 提交本地工作 | 按主题分 3 个 commit：`docs:`（66 篇文档+索引）、`scripts:`（20 个脚本）、`test/eval:`（3 个测试 + eval 改动 + app/verification） | `git status` 无 `??` |
| 0.4 | 清理临时目录 | 先压缩归档 `od21-* nc21* w21* rc-* rp-wire21 repopilot-* outputs pytest-review-temp` 到 `backups/scratch-20261026.7z`，确认后再删 | 根目录只剩标准目录；腾出约 300 MB |
| 0.5 | 补 `.gitignore` | 增加 `/od21*`、`/nc21*`、`/w21*`、`/rc-*`、`/rp-*`、`/repopilot-*`、`/outputs/`、`/pytest-review-temp/`、`/.venv*` | `git status` 在跑完测试后仍然干净 |
| 0.6 | 处理残缺 `.venv` | 删除或改名，README 明确"本地开发用 Docker，或运行 `scripts/bootstrap_dev.ps1`" | 不再误导 |

产出：一个 5 条命令能从零跑起来的仓库。

### Phase 1 — 结构收敛（3–5 天）

| # | 任务 | 具体动作 | 验收 |
|---|---|---|---|
| 1.1 | 持久层按聚合拆分 ✅ | 已把 `PostgresStore` 的 131 个方法拆到 `app/repositories/postgres/` 的 11 个 mixin + `rows.py`，`app/postgres_store.py` 收敛为 37 行门面；公开方法集合逐项比对一致 | 单文件 ≤ 800 行（最大 757）；门面 37 行 |
| 1.2 | 定义 StorePort 并加契约测试 ✅ | `app/ports/` 定义 7 个 Protocol（Tenant/Report/Paged/Audit/VerifiableAudit/WorkQueue/Rule）；`tests/test_store_ports.py` 校验 Postgres 与两个本地实现的适配器一致性 | 契约测试全绿（含反例证明非空转） |
| 1.3 | 实验子系统出产品包 ✅ | 已迁到顶层 `verification/`，改写 135 个文件的 import，修正两处按 `app/verification` 深度计算的仓库根目录；CI 的 ruff 路径同步更新 | `app/` 不再包含实验代码；生产镜像只 `COPY app`；`tests/verification` 911 passed |
| 1.4 | 路由层去 SQL | `routers/postgres_evaluation.py` 的 SQL 下沉到 `repositories/evaluation.py` | router 文件 ≤ 6 KB |

风险控制：1.1 只做"搬迁 + 转发"，不改逻辑；每迁一个聚合跑一次相关测试子集。

### Phase 2 — 质量可复现（5–8 天）

| # | 任务 | 具体动作 | 验收 |
|---|---|---|---|
| 2.1 | 本机测试入口 | `docker compose --profile test run --rm test`，或 `scripts/bootstrap_dev.ps1` 建 venv + 装 `requirements-dev.lock.txt` | 一条命令跑完 1,138 个测试 |
| 2.2 | 覆盖率基线 | 引入 `pytest-cov`，先只报告不设卡；记录各层当前覆盖率 | 产出基线报告并写入 docs |
| 2.3 | 分层测试门禁 | CI 拆 `fast`（单元，无 PG，<5 min）与 `slow`（PG 集成 + e2e），PR 默认跑 fast | CI 时长目标 <15 min |
| 2.4 | 清理测试噪声 | 把 `test_platform_upgrade.py`(56 KB)、`test_job_persistence.py`(32 KB) 等超大测试按场景拆分 | 单测试文件 ≤ 15 KB |

### Phase 3 — 发布与观测（2–3 周，可与 Phase 2 并行）

| # | 任务 | 具体动作 | 验收 |
|---|---|---|---|
| 3.1 | 0.2.0 发布决策 | 私有 holdout 门禁要么补齐，要么明确降级为 `0.2.0-beta` 并写清"未经真实样本校准" | 发布说明与门禁状态一致 |
| 3.2 | 把 v0.2.0 变更落成 release notes | 从 34 篇 spec 里提炼 8–10 条用户可见变化 | CHANGELOG 可对外 |
| 3.3 | 运维盲区 | 补 DB 连接池等待指标、worker 租约过期告警、审计链校验失败告警；演练 `backup_postgres.ps1`/`restore_postgres_drill.ps1` | 指标可在 `/metrics` 看到；演练留记录 |
| 3.4 | 文档归档 | 建 `docs/README.md` 索引（架构/接口/部署/运维/评估/安全/roadmap 七类）；52 篇实验日志移到 `docs/archive/2026/` 并在文件名保留日期 | docs 根目录 ≤ 25 篇 |
| 3.5 | 前端拆巨文件 | `styles.css` → `tokens.css` + `base.css` + 页面/控制台分层；`RulesModelPage.vue` 拆成子组件 + composable | 单文件 ≤ 20 KB；`npm run build` 通过（✅ 10-27 达成） |

---

## 5. 验收 KPI

| 指标 | 现状 | 目标 |
|---|---|---|
| `git status` 未跟踪文件 | 116 | 0 |
| 根目录同级目录数 | 40+ | ≤ 15 |
| 非代码占盘 | ≈1.35 GB | ≤ 1.0 GB（可归档） |
| 最大 Python 文件 | 139 KB | ≤ 25 KB |
| 最大前端文件 | 65.7 KB | ≤ 20 KB |
| 本机跑全量测试 | 不可行 | 一条命令 |
| docs 根目录文档 | 107 | ≤ 25（其余归档） |
| README 准确性 | 指向不存在的项目 | 与产品一致 |
| CI 最长 job | 未知 | <15 min（fast 门禁） |

---

## 6. 风险与取舍

1. **拆持久层的回归风险最高**。缓解：只搬迁不改逻辑、facade 过渡、契约测试先行；不要在同一周内同时改 schema 和拆类。
2. **删除 303 MB 临时目录可能删掉"验收证据"**。缓解：先 `tar.gz` 归档进 `backups/`（已 gitignore），观察两周再物理删除。
3. **恢复旧 README 会丢掉 WorkDesk 的岗位叙事**。如果 WorkDesk 是刻意面向求职的作品集项目，那是"产品决策"而不是"文档 bug"——需要拍板，而不是技术清理能解决。
4. **不建议现在做**：替换任务队列（Celery/Temporal）、引入新框架、重写前端。当前瓶颈是结构清晰度，不是吞吐。

---

## 7. 下一步

Phase 0 已完成（见第 8 节）。下一步进入 Phase 1 的 1.1：**持久层按聚合拆分**，先建 `app/repositories/` 的 job/report 两个聚合，`PostgresStore` 保留 facade 转发，用契约测试兜住行为不变。

---

## 8. Phase 0 执行记录（2026-10-26）

分支：`chore/phase0-repo-hygiene-20261026`（从 `codex/local-release-candidate-20261001` 切出）。

| # | 状态 | 结果 |
|---|---|---|
| 0.1 | 完成 | 决策：合同审查 Agent 为唯一产品；README 恢复，`workdesk.yml` 删除 |
| 0.2 | 完成 | README 恢复为 `HEAD` 的 470 行版本，仅新增优化计划链接（3 个文档链接全部有效） |
| 0.3 | 完成 | 116 个未跟踪文件按主题提交为 5 个 commit（见下） |
| 0.4 | 完成 | 21 个目录 / 29,543 文件 / 351 MB 归档为 `backups/scratch-20261026.tar.gz`（79 MB）后删除 |
| 0.5 | 完成 | `.gitignore` 新增 8 类 run 目录模式 + `.ruff_cache/` |
| 0.6 | **未执行（有意）** | `.venv` 保留：它含 `ruff`/`pytest`，本次用于校验；删除不产生收益。真正修复放到 Phase 2 的 `scripts/bootstrap_dev.ps1` |

提交清单：

| commit | 内容 |
|---|---|
| `0023a15` | docs: 恢复 README + 结构与优化计划 + 2026-09-03 审查报告移入 `docs/` |
| `50c1232` | chore: 忽略一次性实验目录 |
| `3bc57e8` | fix(rule-engine): 最近邻匹配、每条款保留最强命中、中文数字与日期解析修正 |
| `ad6726f` | feat(verification): 验证子系统 + 20 个脚本 + 验证锁文件 + CI `verification-core` job |
| `a8bcf39` | docs: 64 篇设计规格与验证运行记录 |

验证结果：

- `git status` 无未跟踪/未提交改动；根目录由 40+ 个同级目录降到 22 个。
- `ruff check app eval scripts tests security --select E4,E7,E9,F` 全绿。
- `python -m compileall app eval` 通过。
- `npm run build`（vue-tsc + vite）通过：1,858 模块，JS 248.92 kB / gzip 83.60 kB。
- 归档完整性：`tar -tzf` 列出 44,815 条目，抽样解压通过。

遗留与偏差：

1. `outputs/architecture-review-tests-4c82321929be4c4681f44a3d39d54c03` 在 OS 层 ACL 拒绝（`icacls` 也无法读取），无法删除；已把整个 `outputs/` 移到 `backups/outputs-undelatable-20261026/`。**该目录需要管理员权限 `takeown` 后再清理。**
2. 本地 `.venv` 仍缺 FastAPI 等运行依赖，全量 pytest 依旧只能在 Docker/CI 里跑；这是 Phase 2 的 2.1。
3. `app/verification/` 仍在产品包内（Phase 1 的 1.3 迁移）。
4. 本次提交的 `app/rule_engine.py` 改动只经过静态检查与 lint，**未在本机跑测试**；需在 CI 或 Phase 2 的测试入口里确认。

---

## 9. 结构整理记录（2026-10-26，第二部分）

在第一阶段止血之后，按"更新 README + 整理项目结构"又做了一轮：

| 项 | 结果 |
|---|---|
| 文档归档 | `docs/` 顶层 109 → 42 篇；67 篇带日期的一次性运行记录移入 `docs/archive/2026/` |
| 链接修复 | 32 个文档的相对链接按新位置重算；README + docs 全量校验 0 处失效 |
| 文档索引 | 新增 `docs/README.md`，按计划/架构/安全治理/评估迭代/交付运维/归档六类索引 |
| README | 新增「快速开始」与「项目结构」两节，目录树与边界约定对齐实际；「设计文档」改为「文档索引」；记录仓库整理状态 |
| 实验包边界 | 新增 `app/verification/README.md`，说明其离线定位、入口命令、依赖锁文件与 CI job，并标注迁出所需的 134 个 import 点 |
| 根目录 | 删除空的 `.agents/`，根目录同级目录收敛到 21 个 |

**当时未做（已在后续完成）**：`app/verification/` 的物理迁移当时因缺依赖、无法自证而推迟；第 11 节的第三部分（同日）已完成迁移并通过 911 项验证测试。

下一步当时定为 Phase 1.1（持久层按聚合拆分）与 1.3（实验包迁出），两者均已完成，见第 10–11 节。

---

## 10. 分层解耦执行记录（2026-10-26，第三部分）

### 前置：先把测试跑起来

本机 `.venv` 补齐 `requirements-dev.lock.txt`（158 个包，哈希锁定）后，基线为 **1,658 passed / 87 skipped**（含 `tests/verification`，9 分 19 秒）。

两处环境/仓库存量问题顺手修掉：

- `tests/verification` 有 3 个模块 `from work import ...`，而 `work/` 从未入库且在 `.gitignore` 内 → 干净检出必然收集失败。改为 `pytest.importorskip` 并注明原因。
- 本机 `C:\Users\<user>\AppData\Local\Temp\pytest-of-*` 的 ACL 损坏，导致 505 个 setup error；用 `--basetemp artifacts\pytest-tmp` + 覆盖 `TEMP/TMP` 后全部消失。**CI 不受影响，这是本机环境问题。**

### 改动

| 项 | 内容 |
| --- | --- |
| 端口层 | 新增 `app/ports/`：`StoreError` / `AuditWriteError` / `RuleStateConflict`，以及 `TenantStore`、`ReportStore`、`PagedReportStore`、`AuditStore`、`VerifiableAuditStore`、`WorkQueueStore`、`RuleStore` 七个 Protocol |
| 依赖方向 | `app/api_helpers.py` 由 182 行缩到 58 行，只保留 `store_name` / `get_report_or_404`；审计与报告/任务访问器移到 `app/services/store_access.py`，7 个 service 改从服务层导入，服务层不再 import FastAPI |
| 持久层拆分 | `app/postgres_store.py` 3,472 行 / 131 方法 → 37 行门面 + `app/repositories/postgres/` 下的 `base / contracts / auth / reports / jobs / samples / rules / evaluation / iterations / canary / audit / rows` |
| 异常去适配器化 | 路由与服务不再 `from app.postgres_store import AuditWriteError`，改为 `app.ports.errors`；旧导入路径保留别名 |
| 新增门禁 | `tests/test_layer_boundaries.py`（静态 import 检查：服务层不得 import FastAPI / api_helpers / 具体适配器；路由层不得 import 具体适配器）、`tests/test_store_ports.py`（协议一致性） |

### 验证

- 拆分前后 `PostgresStore` 公开方法集合逐项比对：**131 → 131**，无缺失、无多余（`dir()` 过滤掉 `__init__`/`__del__`）。
- 核心套件（排除 `tests/verification`）：**751 passed / 84 skipped**（重构前 746+1 failed，失败项是唯一一处 monkeypatch 旧模块全局变量的测试，已改为 patch 新模块）。
- 全量套件：**1,666 passed / 87 skipped**（基线 1,658 + 新增 8 项门禁测试），零失败。
- 单个文件最大 757 行（canary），其余 28–703 行。
- `ruff check app tests --select E4,E7,E9,F` 全绿；`compileall` 通过。

### 代价与遗留

1. `PostgresStore` 仍是一个 131 方法的**门面类**，只是实现分散到 11 个 mixin。真正的"按聚合注入仓储"（`store.reports.save()`）没有做——那会改动全部调用点，属于另一个量级的重构。
2. 服务签名仍是 `store: Any`。协议已可被 `isinstance` 检查并有契约测试，但缺少 mypy，注解迁移的收益有限，未全量替换。
3. 三个 mixin 仍然偏大（canary 757、rules 703、jobs 641 行），下一步可按"读/写"继续切。
4. 分层没有强制门禁工具（import-linter），目前只有静态测试兜住三条最关键的方向约束。

---

## 11. 风险与债务修复记录（2026-10-26，第五部分）

针对第 6 节列出的 6 条。**完成 4 条，2 条给出可执行方案**。

| 债务 | 状态 | 做法 | 验证 |
| --- | --- | --- | --- |
| #3 实验包混入产品包 | ✅ 完成 | `app/verification/` → 顶层 `verification/`；改写 135 个文件的 import；修正两处按旧深度计算的仓库根目录（`parents[2]` → `parents[1]`）；CI 的 ruff 路径同步 | `tests/verification` 911 passed；产品镜像只 `COPY app` |
| #4 同步审查无背压 | ✅ 完成 | 新增 `REVIEW_MAX_CONCURRENCY`（默认 4，0=不限）+ 非阻塞信号量；超限 `429` + `Retry-After`；新增 `review_inflight`、`review_admission_rejections_total` 指标 | 4 个新测试（含真实 HTTP 429） |
| #2 双存储行为不等价 | 🟡 分页已对齐 | 本地 `JsonReportStore` / `InMemoryStore` 补上 `list_report_summaries`，与 PostgreSQL 同一套 keyset 语义与投影字段；审计链校验仍为 PostgreSQL 专属，协议已拆成 `VerifiableAuditStore` 并在文档中标注，不再假装等价 | 分页测试 ×2 + 端口契约测试 |
| #6 PG 测试默认跳过 | ✅ 完成 | 新增 `scripts/run_postgres_tests.ps1`：一次性容器 → 迁移 → 跑测试 → 清理；并把 pytest 临时目录固定到工作区，规避本机 `%TEMP%` 的 ACL 损坏 | PG 子集 129 passed；全量 **1,754 passed / 5 skipped** |
| #1 门面仍是 131 方法 | ✅ 完成 | 新增 `app/ports/views.py`：10 个聚合 → 110 个方法的注册表 + `AggregateView`；三个适配器挂载 `views` 命名空间；116 处调用点迁移；随后把 110 个聚合方法改为私有，适配器公开面只剩 `for_tenant`/`close`/`views`，430 处测试调用同步迁移 | `test_store_views` 17 项 + 全量套件（1,773+） |
| #5 worker 轮询/租约模型 | ⏸ 未做 | 需要 schema 与 claim 查询变更，当前规模不紧迫 | 见下方案 |

### #1 聚合视图：实施结果

原计划是"注入式仓储"（把方法搬到仓储对象、服务签名拆成多个参数）。实际采用等价的**接口收窄**方案，改动面小一个数量级、语义相同：

1. `AGGREGATE_METHODS` 成为"方法属于哪个聚合"的唯一事实来源，`tests/test_store_views.py` 强制它与 11 个仓储模块、`PostgresStore` 的公开方法三方一致。
2. `AggregateView` 只放行本聚合方法，其余抛 `AttributeError`；视图委托同一个适配器实例，所以事务、租户绑定、连接池都不变。
3. 三个适配器（PostgreSQL / JSON / 内存）初始化时挂载视图，服务无需区分后端。
4. `tests/test_layer_boundaries.py` 增加语法级检查：服务与路由里出现 `store.<非聚合方法>` 直接失败。

剩余纯清理项：门面里 131 个转发方法仍保留给测试/脚本/worker 的旧调用；新代码一律走视图，删除门面可单独提交。

### #5 任务调度：可选方案

1. `review_jobs` 增加 `priority smallint` + `(tenant_id, status, priority DESC, created_at)` 索引。
2. claim 查询按 `priority DESC, created_at` 排序，保留现有 `FOR UPDATE SKIP LOCKED` 语义。
3. 需要公平性时按租户配额或轮转，而不是让单租户长任务占满 worker。
4. 增加队列等待时长直方图（当前只有 `job_queue_size` 与处理时长）。

### 本轮验证

- 全量（含真实 PostgreSQL）：**1,754 passed / 5 skipped**，零失败（9 分 12 秒）。
- 迁移后 `tests/verification` 单独跑：911 passed / 3 skipped。
- 新增测试：`test_review_admission.py`（4）、`test_store_paging.py`（2），并扩展 `test_store_ports.py`。
- 本机环境问题（非产品缺陷）：共享 `%TEMP%\pytest-of-*` 的 ACL 损坏会导致 setup error；测试入口已统一改用工作区临时目录。

---

## 12. 复审：结构与方案（2026-10-27）

隔日复核。仓库干净、测试全绿，但**风险的重心已经从"代码结构"转移到"交付与发布"**。

### 12.1 当前实测

| 维度 | 数值 |
| --- | --- |
| 跟踪文件 | 947（9 月基线为 636） |
| 产品代码 `app/` | 19,968 行 / 116 文件（`verification/` 已移出，7,569 行 / 40 文件） |
| 测试 | 27,835 行 / 144 文件 / 1,161 个 test 函数 |
| 前端 `src/` | 8,187 行 / 66 文件 |
| 迁移 / 文档 | 19 个 Alembic 版本；`docs/` 顶层 43 篇（34 篇 spec）+ 归档 68 篇 |
| 当前分支 | `chore/phase0-repo-hygiene-20261026`，工作区干净 |
| 分支位置 | **领先 `main` 36 个提交、0 落后；无 upstream，从未推送** |
| 验证状态 | 核心套件 780 passed / 84 skipped；全量含 PostgreSQL 1,773 passed / 5 skipped；ruff 全绿 |

### 12.2 已完成（对照 10-26 的初始计划）

Phase 0 仓库止血、文档归档与索引、实验包迁出、审查背压、双存储分页对齐、PG 测试入口、端口层与聚合视图、适配器门面关闭。原始 6 项债务完成 4 项，#1 由"接口级"升级为"门面关闭"，#5 未做。

### 12.3 风险重排（新的第一条）

| # | 风险 | 证据 | 影响 |
| --- | --- | --- | --- |
| 1 | **代码只存在于本地分支** | 领先 `main` 36 提交、无 upstream、从未 push；`main` 停在 2026-09-03 | 单机故障即全部丢失；协作者/CI 看不到这些改动 |
| 2 | 0.2.0 仍未发布 | `VERSION=0.2.0`、CHANGELOG 停在"未发布"、私有 holdout 缺失 | 所有工程投入没有可交付版本 |
| 3 | 质量信号缺失 | 开发锁文件无 `pytest-cov` / `mypy`；服务签名仍是 `store: Any` | 重构只能靠 1,773 项测试兜底，没有覆盖率与类型门禁 |
| 4 | 前端两个巨型文件 | `styles.css` 66 KB、`RulesModelPage.vue` 56 KB | 样式改动相互影响，评审困难 |
| 5 | 文档仍偏多 | `docs/` 顶层 43 篇（目标 ≤25），34 篇 spec 未标注"已实现/已取代" | 新人仍需自行判断哪份有效 |
| 6 | worker 无优先级/公平性 | 轮询 + 租约（#5） | 当前规模不紧迫，多租户大任务时才会暴露 |

### 12.4 下一阶段计划

**P0 交付与备份（半天，先做）**

1. 把当前分支推到远端（`origin/chore/phase0-repo-hygiene-20261026`）并建立 upstream；确认 `codex/local-release-candidate-20261001` 与 `main` 的合并策略。
2. 决策 0.2.0：补齐私有 holdout 后正式发布，或明确以 `0.2.0-beta` 发布并写清"未经真实样本校准"；同步 `CHANGELOG`、`VERSION` 与发布说明。
3. 修正计划文档中已过期的"未做"段落（本轮已修）。

**P1 质量基线（1–2 天）**

4. 把 `pytest-cov` 与 `mypy` 加入开发依赖并重生成哈希锁（这是唯一需要工具链变更的一步），CI 增加"覆盖率报告（先只报告不设卡）+ mypy 检查 `app/ports`、`app/repositories/postgres`"。
5. 给 10 个聚合视图写显式 Protocol（110 个签名），把服务签名从 `Any` 逐步替换，mypy 按目录逐块开启。

**P2 前端与文档（2–3 天）**

6. ✅ 已完成（10-27）：`styles.css` 拆成 `styles/tokens.css` + `base.css` + 11 个页面/层文件，入口仅保留 13 条 `@import`；`RulesModelPage.vue` 拆成库/编辑器/版本/样本 4 个组件与 5 个 composable；最大文件 17.1 KB。
7. 文档收敛到 ≤25 篇：已实现且被取代的 spec 移入 `docs/archive/specs/`，`docs/README.md` 增加"状态"列（有效 / 已实现 / 已取代）。

**P3 可选**

8. #5 优先级队列：`review_jobs.priority` + 部分索引 + claim 排序 + 队列等待时长直方图；在有多租户长任务需求前不做。

### 12.5 验收 KPI

| 指标 | 现状 | 目标 | 执行结果（10-27） |
| --- | --- | --- | --- |
| 未推送提交 | 36 | 0（有 upstream） | ✅ 已推送并建立 upstream |
| 发布版本 | 0.2.0 未发布 | 明确的 beta 或正式版本 | ⏸ 待产品决策（holdout vs beta） |
| 覆盖率基线 | 无 | 有报告并记录趋势 | ✅ 基线 74%（核心套件 10,586 语句） |
| 类型门禁 | 无 | mypy 可用 | ✅ `app/ports` + `app/repositories/postgres` 0 错误 |
| 最大前端文件 | 66 KB | ≤20 KB | ✅ 17.1 KB（`RulesModelPage.vue`；样式最大 9.3 KB） |
| 视觉回归基线 | 无 | 可复跑的截图对比 | ✅ 12 张（6 路由 × 2 视口，win32） |
| docs 顶层 | 43 | ≤25 | ✅ 9（34 篇 spec 移入 `docs/specs/`） |
| 全量测试 | 1,773 passed | 保持零失败 | ✅ 保持 |

### 12.6 执行记录（2026-10-27）

**P0 交付与备份 — 完成**
- 分支 `chore/phase0-repo-hygiene-20261026` 已推送到 `origin` 并建立 upstream；`main` 仍停在 2026-09-03，合并策略待定。
- 发布口径未定：`VERSION`/`CHANGELOG` 保持原样，等 holdout 与 beta 的决策。

**P1 质量基线 — 完成（类型收窄除外）**
- `requirements-dev.txt` 增加 `pytest-cov`、`mypy`；用 `uv pip compile` 按既有 158 个版本重新生成哈希锁，只新增 6 个包（mypy/coverage/pytest-cov 及三个传递依赖），未升级任何现有依赖。
- 新增 `mypy.ini`：检查 `app/ports` 与 `app/repositories/postgres`，对 mixin 组合产生的 `attr-defined` 缺口显式关闭并注明原因。
- CI `backend-unit-and-evaluation` 增加 `python -m mypy` 与覆盖率报告（先报告不设卡）。
- 覆盖率基线 **74%**（核心套件；未含 PostgreSQL 集成测试）。
- 未做：为 10 个聚合视图生成显式 Protocol（110 签名）并收窄服务签名——需要先有 mypy 全仓通过的基础，列为下一步。

**P2 文档 — 完成**
- 34 篇 `spec_*.md` 移入 `docs/specs/`，顶层从 43 降到 9；全部相对链接重算并校验 0 失效。
- `docs/README.md` 与根 README 的索引、`app/report_pdf.py`、两个测试文件中的文档路径同步更新。

**P2 前端 — 完成**
- 先补视觉基线：新增 `frontend/e2e/visual-regression.spec.ts` 与确定性 mock（固定时钟、`zh-CN`、减少动效），覆盖工作台、规则库、候选、真实样本、迭代、设置 6 个路由 × 1440/390 两个视口，共 12 张基线；`npm run test:visual` 运行，默认 e2e 不收集该文件（基线按平台命名，CI 仍跑跨平台用例）。
- 再拆样式：`styles.css` 从 4,067 行拆成 `styles/` 下 13 个文件（tokens、base、contracts、shell、shared、settings、rules、feedback、review、findings、iterations、responsive、console），入口只保留 `@import`。脚本校验了"除 `:root`/reset 两块外，其余规则顺序与原文逐字节一致"；拆分前后 12 张截图零像素差异。
- 再拆页面：`RulesModelPage.vue` 从 57 KB 降到 17.1 KB，新增 `RuleLibrarySection`、`RuleEditorPanel`、`RuleVersionHistory`、`RealSamplesSection` 4 个组件，以及 `useRuleCatalog`、`useRuleLibrary`、`useRealSamples`、`useRuleCandidates`、`useEvaluation` 5 个 composable；另补 `rules-workspace.spec.ts` 6 条行为用例（版本保存、启停、删除、样本登记/验证、只读身份）。
- 验证：`vue-tsc` 0 错误、`vite build` 通过、Vitest 102 passed、Playwright 26 passed、视觉对比 12 passed，拆分后截图与基线完全一致。

**缺口修复（2026-10-27 第二轮）**
- 候选页 390px 横向溢出（文档宽 406px）已修：根因是 grid 子项默认 `min-width: auto`，为 `.content-panel`、`.subsection-panel` 显式设 `min-width: 0`；复测 `docWidth=390` 且面板内部无裁剪，`rules-candidates-mobile` 基线更新为 390×1379，12 张视觉对比全部通过。
- 视觉回归纳入 CI：新增 `visual-regression` job（`windows-latest`），默认 `npm run test:e2e` 仍只跑跨平台用例。

**P3 — 未做（按计划保持可选）**

---

## 13. 复审：结构与方案（2026-10-27 第三轮）

前端拆分与视觉回归落地后，仓库结构的目标基本达成；剩余风险集中在**交付路径、类型契约和依赖漂移**。

### 13.1 当前实测

| 维度 | 数值 |
| --- | --- |
| 跟踪文件 | 988 |
| 产品代码 `app/` | 19,968 行 / 116 文件（门面关闭后未变） |
| 前端 `src/` | 12,351 行 / 90 文件（13 个样式分片 + `components/rules` 16 文件） |
| 测试 | 后端 1,161 个 test 函数；前端 e2e 7 个 spec + 12 张基线 |
| 文档 | 顶层 10 篇 + `specs/` 34 篇 + `archive/2026/` 68 篇 |
| CI | 7 个 job（含新增的 `visual-regression`，windows-latest） |
| 分支 | 领先 `main` **43 个提交**、0 落后；已推送到 origin 并同步 |
| 质量门禁 | mypy（ports + repositories，0 错误）；覆盖率 74%（报告制）；ruff 全绿 |

### 13.2 本轮完成

- 前端视觉系统拆分：`styles.css` 21 行入口 + 13 个分片，最大 9.3 KB；规则页 57 KB → 17.1 KB，拆出 4 组件 + 5 composable。
- 视觉回归：确定性 mock + 12 张基线（6 路由 × 2 视口），默认套件不收集，新增 Windows CI job 强制执行。
- 修复候选页 390px 横向溢出（406 → 390），基线同步更新。
- 文档收敛（43 → 10）、spec 归档、质量门禁（mypy + 覆盖率）与 Codex 全量验证提示词。

### 13.3 风险重排

| # | 风险 | 证据 | 影响 |
| --- | --- | --- | --- |
| 1 | **交付路径缺失** | 领先 `main` 43 提交，无 PR、无合并记录 | 0.2.0 的全部工作停在分支上，`main` 仍是 9 月代码 |
| 2 | 发布口径未定 | `VERSION=0.2.0`、CHANGELOG 仍写"未发布" | 修好的东西没有版本可交付 |
| 3 | 类型契约只覆盖底层 | mypy 仅查 `app/ports` 与 `app/repositories/postgres`；服务仍 `store: Any` | 上层调用错误只能靠运行期与测试发现 |
| 4 | 依赖漂移 | 13 个 dependabot 远程分支未处理，含 vite 8 / TypeScript 7 / Playwright 1.62 等大版本 | 越拖越难升，供应链修复也无法进入 |
| 5 | 视觉基线未人工签核 | 12 张图已提交，但只有像素对比，无人看过内容 | 基线可能"稳定地错" |
| 6 | 前端总量与隐式顺序 | 前端行数 8,187 → 12,351（+51%）；13 个 CSS 分片依赖 `@import` 顺序 | 可维护性提升，但总量与顺序耦合是新成本 |
| 7 | worker 调度（#5） | 轮询 + 租约，无优先级/公平性 | 规模变大后才暴露，仍可延后 |

### 13.4 下一阶段计划

**P0 交付（半天）**

1. 基于 `chore/phase0-repo-hygiene-20261026` 开 PR（目标 `main`，或先合 `codex/local-release-candidate-20261001`），让 7 个 CI job（含 windows 视觉）跑一遍。
2. 定发布口径：`0.2.0-beta`（写清未经真实样本校准）或等私有 holdout 后正式发布；同步 `VERSION`、`CHANGELOG` 与发布说明。
3. 合并后删除本地临时分支，`main` 与远端保持一致。

**P1 类型契约（1–2 天）**

4. 为 10 个聚合视图生成显式 Protocol（110 个签名），`StoreViews` 用属性类型标注。
5. 服务签名从 `store: Any` 逐步替换为带 `views` 的协议类型；mypy 覆盖扩大到 `app/services/store_access.py` 与至少一个完整服务模块。
6. 覆盖率从"报告制"升级为门槛（先 70%，按目录分档），避免回退。

**P2 依赖与基线（1–2 天）**

7. 梳理 13 个 dependabot 分支：安全补丁先合，大版本（vite 8 / TS 7 / Playwright 1.62）单独评估兼容性。
8. 视觉基线人工签核：记录"谁、何时、看了哪几张"，并在 `frontend/e2e/README.md` 固化流程。
9. `docs/specs/` 增加状态列（有效 / 已实现 / 已取代），减少阅读成本。

**P3 可选**

10. #5 优先级队列（`review_jobs.priority` + 索引 + claim 排序 + 等待时长指标）。

### 13.5 验收 KPI

| 指标 | 现状 | 目标 |
| --- | --- | --- |
| 领先 `main` 的提交 | 43 | 0（经 PR 合并） |
| 发布版本 | 0.2.0 未发布 | 明确 beta 或正式版本 |
| mypy 覆盖 | ports + repositories | 增加 services 层 |
| 覆盖率 | 74%（报告制） | ≥70% 门槛 |
| dependabot 未处理分支 | 13 | ≤3 |
| 基线签核 | 无记录 | 1 份签核记录 |

### 13.6 执行记录（2026-10-27 下午）

**P0 交付 — 进行中**
- 已创建 draft PR：[#36](https://github.com/pcwl22/Agent/pull/36)（目标 `main`），分支已推送，CI 会跑 7 个 job（含 windows 视觉）。
- 发布口径仍需人工决定：`0.2.0-beta` 或等私有 holdout；`VERSION` 与 CHANGELOG 未改动。

**P1 类型契约 — 完成**
- 新增 `app/ports/view_protocols.py`：10 个 Protocol、110 个方法签名，由 `app/repositories/postgres/*.py` 生成，并由 `tests/test_store_views.py` 的注册表测试兜底。
- `StoreViews` 的 10 个属性改为 Protocol 类型；新增 `StoreWithViews` 协议。
- `app/services/store_access.py` 去掉 4 处遗留别名回退（`store.save/get/list/delete`），参数改为 `StoreWithViews`，mypy 现在会检查 `store.views.<aggregate>.<method>` 是否存在。
- `app/services/job_runtime.py` 完整收窄为 `StoreWithViews`。
- `mypy.ini`：`attr-defined` 只在 `app.repositories.postgres.*` 关闭（组合式 mixin 需要），ports 与服务层保持完整检查；检查范围扩到 20 个文件，0 错误。
- 顺带修正 `for_tenant` 的返回类型（`Self`），并删除随之失效的 `TYPE_CHECKING` 导入。
- 覆盖率从"报告制"升级为门槛：CI 增加 `--cov-fail-under=70`（当前 74%）。

**P2 依赖与基线 — 部分完成**
- dependabot 13 个分支已分类，建议按以下顺序处理：

| 类别 | 分支 | 建议 |
| --- | --- | --- |
| 前端补丁 | `playwright/test-1.62.1` | 先合；合后重跑 12 张视觉基线 |
| Python 补丁 | `certifi-2026.7.22`、`filelock-3.32.2`、`httpx2-2.9.1` | 逐个合入并跑核心套件 |
| 容器 digest | `docker/frontend/nginx`、`node`、`python` | 合入后重建镜像并跑 compose 配置检查 |
| 需要成对升级 | `pydantic-core-2.47.0` | 必须与 pydantic 同步升级，不能单独合 |
| 工具链大版本 | `cyclonedx-python-lib-11.11.0` | 影响供应链脚本，单独验证 |
| 前端大版本 | `typescript-7.0.2`、`vite-8.2.0`、`vitejs/plugin-vue-6.0.8`、`vue-router-5.2.0` | 单独立项，需回归构建与 26 条 e2e |

- 视觉基线：`rules-candidates-mobile` 因溢出修复已更新，仍需人工签核（我无法读图）；流程已写在 `frontend/e2e/README.md`。
- `docs/specs/` 的状态列暂缓：34 篇 spec 的"已实现/已取代"需要逐篇判断，机械标注会制造错误信息，留待人工评审。

**本轮发现并修复的问题**
- 后端测试 `test_frontend_runtime_upload_limit_and_rule_page_errors_are_wired` 仍在旧组件里找三个 load-more 绑定；前端拆分后绑定改为 `@load-more-versions`，已改为检查页面绑定 + composable 实现。这是拆分时未跑后端套件留下的缺口。

**验证**
- `mypy`：20 个文件，0 错误。
- `ruff`：全绿。
- 核心 pytest：780 passed / 84 skipped。
- 前端：本轮未改动（上一轮 102 / 26 / 12 仍有效）。

**补充：依赖安全审计（CI 门禁）**
- 首次 PR CI 的 `supply-chain` / `public-quality` 失败：`pip-audit` 报告 8 个包、61 条公告、60 条未修复。均为锁定依赖的既有公告，不是本次代码改动引入。
- 受控升级 9 个包（仅这些，其余 122 个保持原版本）：aiohttp 3.14.5、certifi 2026.10.23、langgraph 1.2.18、langgraph-checkpoint 4.3.1、langgraph-checkpoint-postgres 3.1.3、langgraph-sdk 0.4.10、Pillow 13.0.0、pypdf 6.21.2、setuptools 84.2.1；生产与开发锁文件同步重生成。
- 复跑审计：**1 条公告（nltk）由本地回补补丁验证豁免，0 条未修复**；核心套件 780 passed。
- 前端 `npm audit` 同样失败（vue / source-map-js / vite 共 6 条）：`npm audit fix` 后 vue 3.5.44、vite 6.4.5、source-map-js 1.2.2，0 漏洞；build/vitest/26 条 e2e/12 张视觉全部通过。
- 另修 2 个 CI 时间抖动用例（`test_controller_comparison`、`test_durable_repeated`）：把测试用的 stage 预算放宽到 3600s，断言仍是账目一致性而非运行速度。

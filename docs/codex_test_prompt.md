# Codex 全量测试提示词

把本文件内容作为一条指令交给 Codex（见 README 末尾的命令）。目标：在当前仓库跑完所有测试层，确认零失败；只在测试暴露真实缺陷时做最小修复，不得通过放宽断言、跳过用例或更新快照来“变绿”。

## 0. 环境

- Python 3.12；Node.js 22；Docker 可用（PostgreSQL 集成测试需要）。
- 安装依赖（哈希锁定，不要改装未锁定包）：

```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1
. .venv/bin/activate
python -m pip install "pip==25.1"
python -m pip install --require-hashes -r requirements-dev.lock.txt
python scripts/apply_nltk_patch.py
python -m unittest security.nltk_backport.regression -q
```

Windows 注意：本机 `%TEMP%\pytest-of-*` 可能带坏 ACL，所有 pytest 调用都加 `--basetemp artifacts/<name>` 并把 `TEMP`/`TMP` 指向 `artifacts/tmp`。

## 1. 后端静态检查

```bash
ruff check app verification eval scripts tests security --select E4,E7,E9,F --ignore E402
mypy
python -m compileall -q app eval
```

期望：全部通过；当前 mypy 覆盖 48 个文件，新增模块后以配置和实际结果为准。

## 2. 核心测试（不依赖 PostgreSQL）

```bash
pytest tests -q --allow-missing-postgres --ignore=tests/verification \
  --basetemp artifacts/pytest-core --cov=app --cov-report=term --cov-fail-under=70
```

期望：零失败，覆盖率不低于 **70%**；测试数量随开发变化。2026-10-28 的实测结果见[优化验收记录](archive/2026/optimization_delivery_validation_20261028.md)。

## 3. PostgreSQL 集成测试

优先用仓库脚本（自带一次性容器、迁移与清理）：

```bash
# Windows
pwsh scripts/run_postgres_tests.ps1 -TestPath "tests"
```

没有 pwsh 时手工执行：

```bash
docker run -d --name ca-tests-pg \
  -e POSTGRES_DB=contract_agent_test -e POSTGRES_USER=contract_agent \
  -e POSTGRES_PASSWORD=integration-test-password \
  -p 127.0.0.1:15442:5432 \
  postgres@sha256:57c72fd2a128e416c7fcc499958864df5301e940bca0a56f58fddf30ffc07777
export DATABASE_URL=postgresql://contract_agent:integration-test-password@127.0.0.1:15442/contract_agent_test
export TEST_DATABASE_URL=$DATABASE_URL
export APP_ENVIRONMENT=development
python -m alembic upgrade head
pytest tests -q --basetemp artifacts/pytest-pg
docker rm -f ca-tests-pg
```

期望：零失败。当前分层验收分别运行产品测试和验证实验：产品 PG 回归为 880 passed / 2 skipped，验证实验为 911 passed / 3 skipped；Milvus 的两项跳过须在独立检索栈中补跑。不要把历史总数作为断言。

## 4. 验证实验子系统

```bash
pytest tests/verification -q --allow-missing-postgres --confcutdir=tests/verification \
  --basetemp artifacts/pytest-verification
```

期望：**911 passed / 3 skipped**（3 个 skip 依赖本地 `work/` 目录，属预期）。

## 5. 前端

```bash
cd frontend
npm ci
npm run build                 # vue-tsc --noEmit + vite build
npm run test -- --run         # vitest
npm run test:e2e              # Playwright 默认套件（不含视觉）
```

期望：
- `npm run build` 通过（CSS ≈54 kB / JS ≈262 kB）
- Vitest **18 files / 102 passed**
- Playwright **26 passed**

## 6. 视觉回归（仅 Windows）

```bash
npm run test:visual
```

期望：**12 passed**，与 `e2e/__screenshots__/visual-regression.spec.ts/*-win32.png` 零像素差异。
基线是按平台命名的：Linux/macOS 上无法复用 win32 基线，如无 Windows 环境，把本步骤标记为 blocked 并说明原因，不要更新基线。

## 7. 失败处理规则

1. 先复现并给出完整 traceback；判断是环境问题（Docker/网络/TEMP ACL）、测试缺陷还是产品缺陷。
2. 只有产品缺陷才改 `app/` 或 `frontend/src/`；改完必须重跑受影响的层与全量核心套件。
3. 禁止：删除/跳过用例、放宽断言、`--update-snapshots` 掩盖差异、引入未锁定依赖。
4. 若某层因环境不可用而无法执行，明确标记 **blocked**，不要写成通过。

## 8. 输出格式

最后输出一张表：

| 层 | 命令 | 结果 | 备注 |
|---|---|---|---|
| 静态检查 | ruff / mypy / compileall | pass/fail | |
| 核心测试 | pytest（无 PG） | n passed / n skipped, cov % | |
| PG 集成 | run_postgres_tests.ps1 | n passed / n skipped | |
| 验证子系统 | pytest tests/verification | n passed / n skipped | |
| 构建 | npm run build | pass/fail | 产物大小 |
| 单元 | vitest | n passed | |
| E2E | playwright | n passed | |
| 视觉 | test:visual | n passed | 仅 Windows |

并在表格后列出：失败项的根因、修复内容（如有）、未覆盖或 blocked 的部分。

## 9. 历史基线（2026-10-27，用于对照，不是硬编码断言）

- 核心：780 passed / 84 skipped，覆盖率 74%
- 全量含 PG：1,773 passed / 5 skipped
- 验证子系统：911 passed / 3 skipped
- 前端：Vitest 102、Playwright 26、视觉 12

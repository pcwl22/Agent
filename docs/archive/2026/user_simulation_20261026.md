# 真实用户模拟测试记录（2026-10-26）

复现 CI `real-user-workflow` 的流程，在**隔离环境**中跑一次真实浏览器操作，不接触生产数据、不调用外部模型。

## 环境

| 项 | 配置 |
| --- | --- |
| 数据库 | 独立 PostgreSQL 容器（`postgres@sha256:57c72fd2…`），`127.0.0.1:15441`，全新数据卷 |
| 后端 | 原生 `uvicorn app.api:app --port 18085`，`APP_ENVIRONMENT=development`，`LLM 关闭`（无 API Key），40 条运行时规则 |
| 前端 | `vite dev`，`127.0.0.1:4173`，`/api` 代理到 18085 |
| 账号 | `contract-maker-1`、`evaluation-checker-1`、`local-admin`，租户 `ci-tenant`，凭证由脚本临时生成（仅在本地 `artifacts/`，未入库） |
| 浏览器 | Playwright chromium（headless），Node 24.11 |

## 结果

| 套件 | 用例 | 结果 |
| --- | --- | --- |
| `e2e/real-user-simulation.spec.ts` | maker 审查合同 + checker 复核受治理样本 | **passed**（5.9s） |
| `e2e/real-layout-audit.spec.ts` | 全部导航页在 1440/390 视口内不溢出 | **passed**（2.7s） |
| `e2e/contracts.spec.ts` + `e2e/navigation.spec.ts` | 常规前端流程回归 | **20 passed**（10.0s） |

合计 **22 个用例通过，0 失败，0 页面运行时错误**。

## 实际走通的路径（含服务端证据）

| 用户动作 | 服务端证据 |
| --- | --- |
| 三种角色登录（maker / checker / admin） | `POST /auth/login` 均 200 |
| 上传合同 → 选择乙方视角 → 同步审查 | `POST /review` 200，报告落库 1 份 |
| 确认首条发现 | 审计 `finding.update_status` |
| 报告归档可见 | 审计 `report.create` |
| 登记真实样本 | `POST /evaluation/real-samples` 200，审计 `evaluation.real_sample.create` |
| checker 复核样本 | `POST …/verify` 200，审计 `evaluation.real_sample.verify` |
| maker 尝试删除样本 | `DELETE …` **403 Forbidden**（RBAC 生效，样本仍在） |
| admin 删除样本 | `DELETE …` 200，审计 `evaluation.real_sample.delete` |
| 迭代控制台布局 | 1440 宽无横向溢出；列表可滚动；详情高度 ≤ 列表高度；390 宽无溢出 |

## 未纳入本次

- `e2e/risk-user-simulation.spec.ts`：断言依赖**已签名的规则制品**（`rule_artifact_key_id=risk-user-simulation-20261001`）与专用部署，并包含异步 worker 场景。本次没有配置签名制品，因此未运行；它也不在 CI 的 `real-user-workflow` job 内。
- 异步任务与四个 Agent 的状态恢复：需要 `worker` 进程配合；本次以同步审查为主，且未配置 LLM。

## 复现要点

1. 起一个独立 PostgreSQL，执行 `alembic upgrade head` + `scripts/provision_tenant.py --tenant-id ci-tenant`。
2. 用 CI 同款脚本生成三个用户（`APP_USERS_JSON`）与会话密钥文件，后端以 `APP_ENVIRONMENT=development` 启动。
3. 前端 `VITE_BACKEND_PROXY_TARGET` 指向后端，`USER_SIM_ENABLED=1`、`USER_SIM_RUN_REVIEW=1`、`USER_SIM_API_BASE` / `USER_SIM_FRONTEND_URL` 指向本次端口，凭证通过 `USER_SIM_*_PASSWORD` 注入。
4. `npx playwright test e2e/real-user-simulation.spec.ts e2e/real-layout-audit.spec.ts`。

> 截图（工作台、审查发现、确认后、报告归档、真实样本）保存在本地 `artifacts/usersim/shots/`，`artifacts/` 已被 Git 忽略，不随仓库分发。

# 分阶段优化交付验证记录

日期：2026-10-28（Asia/Shanghai）。范围是当前本地工作区的阶段 1–4 改动及阶段 5 验收。

## 代码与环境身份

- 分支：`chore/phase0-repo-hygiene-20261026`。
- 基础 HEAD：`806446c44a8e7a6208481f9e5885f947f9f172dc`；本次优化尚未提交，不能只用 HEAD 标识本次验证内容。
- 源码清单：`artifacts/optimization-20261028/source-manifest.json`，610 个源代码、配置、规则和测试文件；清单内容摘要 `a1823176fd182b7a8dde9b8522f15c70054cefd772cb4ab70960043d0250d07c`。文档不在该运行代码清单中。
- 本地 Windows Python 3.12.13；Docker Engine 29.8.2。前端在 `npm ci` 后按 package-lock 运行；容器使用哈希锁定的生产依赖。
- 后端镜像：`contract-agent-backend:optimization-20261028`，ID `sha256:eeff0a656ac5ae81674771f71302d268e2566cbd88f7ca0c4c2deb8737e234a0`。
- 前端镜像：`contract-agent-frontend:optimization-20261028`，ID `sha256:7793b044a6320b604e05d27f48b64e448bb7a8beca560b9c10176ae554ad50d7`。

## 验证结果

| 层 | 结果 | 范围 |
| --- | --- | --- |
| 静态检查 | 通过 | mypy 48 个文件；Ruff 检查 app/verification/eval/scripts/tests/security；compileall 和 diff 检查 |
| 核心后端 | 798 passed / 84 skipped | 无 PG 的产品测试，覆盖率 74.73%，70% 门槛通过 |
| PostgreSQL | 880 passed / 2 skipped | 独立临时数据库，全部迁移至 20261001_0019；包含隔离、审计、任务、持久化 checkpoint 恢复 |
| Milvus | 2 passed | 上一行跳过的两个真实检索测试，在独立 Milvus/etcd/MinIO 项目补跑通过 |
| 验证实验 | 911 passed / 3 skipped | 独立 `tests/verification --confcutdir=tests/verification`，未启用真实外部模型 |
| 前端构建/单元 | 通过 / 102 passed | 锁文件安装；Vite 6.4.5，CSS 54.39 kB、JS 265.13 kB（未 gzip） |
| 前端 E2E | 26 passed | 默认便携用例，包含 mock API 的界面行为 |
| 视觉回归 | 12 passed | Windows 基线未更新 |
| 镜像构建 | 前后端均通过 | 后端哈希锁安装、NLTK 回补验证与 14 项回归、pip check 通过 |
| 容器链路与配套恢复 | 通过 | 真实 Nginx/API/独立 Worker/PostgreSQL，使用合成合同 |

## 容器恢复验证

在随机项目 `agent-opt-687ac5534f` 中完成两轮审查：第一轮上传与审查后，验证四个 Agent 完成及 Markdown/PDF/DOCX 导出。
随后停止 worker、创建排队任务、停止 API，在无写入窗口导出数据库并复制配套数据卷。
恢复至独立数据库 `contract_agent_restore_opt` 和另一数据卷，重建 API/worker、重载 Nginx，排队任务继续完成且报告再次导出成功。
恢复后的已完成 checkpoint 在输入载荷不存在时仍能直接返回原报告。

恢复步骤已完整复跑，无需人工干预。数据库备份摘要：
`98c4fcc8d427bb7526a85ccd1203127c653cdd01e96e4db5c9f69cc565c78307`。
执行脚本、临时 Compose、日志和 JSON 证据位于 `artifacts/optimization-20261028/`，均被 Git 忽略。
临时容器、网络和数据卷由脚本清理；保留新镜像和本地验证证据。既有 RC 及其他项目服务未变更。

发现的运行细节：Nginx 保留配置加载时解析的后端地址；后端容器重建后需要重载 Nginx。
初轮演练验证了该操作，随后写入恢复脚本并全流程复跑通过；运行手册已补充该步骤。

## 本机性能基线

环境为开发配置、单份合成合同、外部 LLM 与 RAG 关闭，查询走真实 Nginx/API/PostgreSQL。
每档 100 次报告列表查询，无请求失败。

| 并发 | P50 | P95 | 吞吐 |
| --- | --- | --- | --- |
| 1 | 7.76 ms | 30.31 ms | 90.86 req/s |
| 4 | 17.06 ms | 23.43 ms | 224.58 req/s |

该合成合同异步审查完成约 0.65 秒。以上是小样本本机基线，未覆盖大规模数据库、长合同、真实模型、持续负载或多租户公平性，不作为生产 SLO。

## 远端与发布边界

只读核实 [PR #36](https://github.com/pcwl22/Agent/pull/36)：OPEN、非草稿、mergeStateStatus=CLEAN；
基础 HEAD 的 CI 与 public-quality 成功，governed-release-gate 为 SKIPPED。
这些结果不包含当前尚未提交的优化工作区；本次没有推送、合并或发布。

真实人工标注并独立复核的私有 holdout 仍是正式发布前置条件。容器演练使用开发配置；
生产登录配置、签名规则基线、实际业务数据规模及真实模型质量应在具备条件后单独验收。

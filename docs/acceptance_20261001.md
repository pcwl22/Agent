# 0.2.0 本机发布候选验收记录

验收日期：2026-10-01，Asia/Shanghai。原代码基线：`292745b`。
本机已部署 `0.2.0-rc.local.20261001`，入口 http://127.0.0.1:18083 。
工程验收通过；正式 0.2.0 质量发布未通过。真人完整标注、合格独立 holdout 均为 0。
本轮修复已固定在发布候选分支并获授权推送至 [草稿 PR #29](https://github.com/pcwl22/Agent/pull/29)，
远端检查结果以 `../work/acceptance-20261001/release-readiness.json` 为准。

## 最终验收结果

| 项目 | 结果 | 范围与证据（相对仓库根目录） |
| --- | --- | --- |
| 后端全量回归 | 772 passed，57.93 秒，无跳过 | 真实隔离 PostgreSQL/Milvus；模型模拟；`work/acceptance-20261001/backend-tests-rc-checkpoint-final.xml` |
| 前端单元测试与构建 | 102 passed，18 个文件；构建通过 | 更新 Vitest 后重跑；`frontend-tests-fixed.log`、`frontend-build-fixed.log` |
| 常规浏览器测试 | 20 passed（上一轮） | 路由模拟测试；与真实后端流程分开 |
| 实际本机浏览器流程 | 1 passed | 当前 Nginx/production 鉴权、三个角色、实际上传审查/反馈/样本流程/越权拒绝；`local-production-browser.log` |
| 异步 worker 与四 Agent | 通过 | 停 worker 后 queued，启动后 succeeded，四 Agent completed；报告签名状态 signed |
| 重启与镜像回退/恢复 | 通过 | 会话、任务、报告和 Markdown/DOCX/PDF 保留；两个兼容 schema 0019 候选镜像；`local-deployment-acceptance.json` |
| 本机数据库迁移 | 通过 | 新库及既有候选库升级到 `20261001_0019`；checkpoint 建表由迁移账号完成 |
| checkpoint 隔离与恢复 | 通过 | runtime 无 CREATE；租户不能读写其他租户的 thread；持久断点恢复集成测试通过 |
| 当前候选数据库/文件恢复 | 通过 | 26 表、792 行、8 文件哈希一致；107 checkpoint；受限登录恢复后读取任务/报告并导出三格式；`local-restore-acceptance.json` |
| 原隔离库恢复 | 通过（上一轮） | 26 表、2,963 行、23 文件；ACL-free 旧备份被拒绝；`restore-acceptance.json` |
| Milvus 逻辑恢复 | 通过 | 4 行、8 维本地确定性嵌入；向量/元数据/检索 ID 和分数一致，租户过滤保留；`milvus-restore.json` |
| 100 页 PDF 审查 | 通过 | 3 次，82,891 字符，所有页标记保留；最慢 8.419 秒；`long-document-acceptance.json` |
| OCR 关闭时扫描件处理 | 通过负向验收 | report pipeline_status=failed、PARSE_EMPTY；任务成功表示报告已生成，不能计作合同审查质量成功；真实 OCR 未验证 |
| Python 依赖审计 | 0 未解决发现 | urllib3 升至 2.8.0；NLTK 本地回补源码哈希验证；`release-audit-fixed/python-remediation.json` |
| 前端依赖审计 | 0 vulnerabilities | Vitest 4.1.11；`frontend-audit-fixed.json` |
| 静态与制品检查 | 通过 | 与 CI 相同 Ruff E4/E7/E9/F、忽略 E402；compileall；Git diff whitespace；Linux 后端/前端镜像构建 |
| 公开开发评估 | 70 标签用例、250 smoke 通过（上一轮） | 50 complete、20 partial；partial 仍有 137 项待人工核查命中，不能替代 holdout |
| 正式 release 模式门禁 | 阻断，退出 2 | 缺少至少一个私有 holdout；`formal-release-gate.log`；未降低门禁或替代数据 |

上述工作目录证据均在 `../work/acceptance-20261001/`。测试和浏览器样本均为自动化合成数据，
不计作真人标注、数据授权或独立质量真值。Milvus 验收不涵盖 etcd/MinIO 完整灾难恢复或真实嵌入质量。

## 部署与性能范围

本机 production 安全配置、持久 PostgreSQL/Redis/数据卷、异步 worker 和 40 条签名规则已运行。
独立随机凭证保存在受保护、Git 忽略的 `data/secrets/local-rc-20261001/`，原 `.env` 未修改。
LLM、RAG、OCR 关闭，租户外发 deny。模型凭证认证失败已按用户要求暂缓。
前端/后端/数据库均只绑定 127.0.0.1；启动、登录、备份和迁移兼容性见 [运行手册](local_release_20261001.md)。

硬件：Intel i7-13650HX，20 逻辑处理器，约 15.6 GiB 内存。
此前短合同基线：120 请求、4 并发，查询 P95 49.56 ms、0 错误；6 次短合同审查最大 5.40 秒。
本轮 100 页 PDF 在执行前单独设定 120 秒预算，3 次耗时 5.610/8.143/8.419 秒。
三个样本用最大值描述 P95，不代表稳定负载分布、真实复杂合同、OCR 或 LLM/RAG 性能。

## 修复的实际问题

1. 备份/恢复的 `--no-acl` 丢失运行角色权限，曾导致恢复后的启动失败。现在保留 ACL，
   恢复时校验 schema 版本及运行角色读权限；支持隔离容器和绝对路径。新集群还需预置角色。
2. production 受限 worker 的 LangGraph `setup()` 尝试建表，被 PostgreSQL 拒绝。
   新增 owner 管理的 checkpoint 迁移、受限读写、强制租户 RLS 和 tenant:task thread id。
   旧 public checkpoint 表保留但不自动复用；迁移和回退边界详见运行手册。
3. 签名基线初始化新增 `--if-needed`：有效签名/审计链存在时保留当前版本；审计损坏仍拒绝。
4. 测试中异步重试 Timer 进入后续测试，污染租户检查。仅在测试 fixture 中跟踪并取消遗留 Timer。
5. 更新 urllib3/Vitest 与对应锁文件，排除 Docker context 中的 outputs/backups。

## 人工材料已交付


- 12 份空白工作表，40 条规则目录，480 个逐规则判断位置。
- 统一标注/独立复核指南、来源 URL 与原件 SHA-256、授权和历史用途登记、身份与划分字段。
- 采购清单第 5–18 页 540 行的名称、型号、数量完成助手辅助核对，记录 15 项修正；保留原始 OCR 与核对值。
- 14 张原件表格放大图；14 项待业务确认问题，包括原件单位/数值异常、跨页重复和正文/附表差异。
- Excel 五个工作表已检查公式、输入约束和渲染；同一标注/复核账号被阻止，授权不全保持待确认。

材料位置：`../data/external/人工标注交接包_20261001/`。
Excel 和交接 ZIP 位于 `../outputs/01a0f16e-bf1d-7b43-b20d-d03eea537f9d/`。
字段辅助核对不代表制造商/品牌全部逐字确认、真人标签、全文脱敏确认或来源使用授权。

职责按用户授权分配为：项目负责人确认数据用途；合同业务人员标注；另一名有验证权限的人员独立复核。
实际姓名/账号、授权结论、规则判断均保持空白。真人完整标注数、合格独立 holdout 数均为 0。
浏览器测试的合成样本用于隔离测试库及本机候选验收，不计入质量真值或真人标注。

## 正式发布剩余条件

1. 获授权人员确认来源用途、脱敏和 14 项问题；完成真人标注及另一人的独立复核。
2. 数据负责人核查调优历史、排重、覆盖，冻结未暴露的独立私有 holdout，提供授权声明并 validate。
3. 在持有合格私有数据的环境运行 governed-release-gate；仓库查询未发现 PRIVATE_HOLDOUT_B64 Secret。
4. 核对候选提交对应的远端 CI；基线 292745b 的 CI 成功不能覆盖新修改。
5. 有效模型/嵌入凭证就绪后补充真实 LLM/RAG 验证；需要扫描件能力时另行验证真实 OCR。

本机候选准备和工程部署已经完成，不能据此宣称正式 0.2.0 质量发布完成。
没有创建正式 GA 标签或 GitHub Release。原 `项目审查报告.md` 保留未改。

## 证据与环境收尾

有效当前候选备份在 `../backups/acceptance-20261001/local-rc-0019/`，包含 dump、文件 ZIP、元数据和哈希清单。
早期 `acl-preserved/` 为旧 schema 0018 的有效演练备份；根目录旧 runtime.dump 仅为 ACL 负向测试。
当前恢复演练在同一 PostgreSQL 集群新建数据库，未覆盖主库；不证明密钥或集群角色的灾难恢复。
本机候选服务保持运行，隔离验收 PostgreSQL/Milvus 依赖在验收结束后停止。
首次 checkpoint 建表失败和 Docker 多平台镜像标识诊断保留在日志中；最终结果以上表最终证据为准。

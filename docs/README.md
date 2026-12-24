# 文档索引

本目录只保留**仍然有效**的产品、部署、运维与评审文档；设计规格集中在 [`specs/`](specs/)，带日期的一次性 pilot / smoke / verification 运行记录归档在 [`archive/2026/`](archive/2026/)，不再随代码演进更新。

## 计划与评审

| 文档 | 说明 |
| --- | --- |
| [project_showcase.md](project_showcase.md) | 当前求职展示范围、简历文案、五分钟演示与证据清单 |
| [optimization_execution_20261028.md](optimization_execution_20261028.md) | 当前分阶段优化任务、验收条件与执行状态 |
| [optimization_delivery_validation_20261028.md](archive/2026/optimization_delivery_validation_20261028.md) | 本轮源码与镜像身份、PG/Milvus/前端验证、恢复演练和本机性能结果 |
| [optimization_plan_20261026.md](optimization_plan_20261026.md) | 历史结构盘点及 10 月 26–27 日的优化执行记录 |
| [project_review_20260903.md](project_review_20260903.md) | 合同智能审查 Agent 全面审查报告（架构、安全、测试、数据库） |
| [agent_portfolio_job_alignment_2026-10-14.md](agent_portfolio_job_alignment_2026-10-14.md) | 面向 AI 应用 / Agent 岗位的作品集方向与验收建议 |

## 架构与前端

| 文档 | 说明 |
| --- | --- |
| [multi_agent_architecture.md](multi_agent_architecture.md) | 多 Agent 架构、执行链路、报告接口与评分定义（0.2.0） |
| [spec_layered_decoupling.md](specs/spec_layered_decoupling.md) | 后端分层解耦：路由 / 服务 / 领域 / 持久化边界 |
| [spec_vue_frontend.md](specs/spec_vue_frontend.md) | Vue 前端替换 Streamlit 的迁移规格 |
| [spec_platform_upgrade.md](specs/spec_platform_upgrade.md) | 生产平台化升级 |
| [spec_frontend_navigation_and_real_sample_picker.md](specs/spec_frontend_navigation_and_real_sample_picker.md) | 前端导航一致性与真实样本规则选择 |
| [spec_iteration_console_resilience.md](specs/spec_iteration_console_resilience.md) | 迭代控制台兼容性 |
| [spec_connection_health_invalidation.md](specs/spec_connection_health_invalidation.md) | 前端连接验证状态 |

## 安全与治理

| 文档 | 说明 |
| --- | --- |
| [spec_enterprise_identity_rbac.md](specs/spec_enterprise_identity_rbac.md) | 企业身份与 RBAC 最小切片 |
| [spec_session_auth.md](specs/spec_session_auth.md) | 用户登录与会话认证 |
| [spec_enterprise_tenant_isolation.md](specs/spec_enterprise_tenant_isolation.md) | 多租户隔离（schema + RLS + runtime 角色） |
| [spec_enterprise_append_only_audit.md](specs/spec_enterprise_append_only_audit.md) | 追加式审计哈希链 |
| [spec_enterprise_artifact_signing.md](specs/spec_enterprise_artifact_signing.md) | 规则 Artifact 签名 |
| [spec_enterprise_maker_checker.md](specs/spec_enterprise_maker_checker.md) | Maker-Checker 双人复核 |
| [spec_enterprise_governed_rule_mutations.md](specs/spec_enterprise_governed_rule_mutations.md) | 规则治理写入的强审计 |
| [spec_enterprise_dlp.md](specs/spec_enterprise_dlp.md) | 反馈迭代 DLP |
| [spec_enterprise_agent_execution_integrity.md](specs/spec_enterprise_agent_execution_integrity.md) | Agent 执行完整性（降级、失败与状态记录） |
| [spec_reliability_hardening.md](specs/spec_reliability_hardening.md) | 可靠性与安全加固 |
| [spec_enterprise_hardening_followup.md](specs/spec_enterprise_hardening_followup.md) | 企业发布加固补充 |
| [spec_deployment_hardening.md](specs/spec_deployment_hardening.md) | 部署边界加固 |
| [spec_observation_canary.md](specs/spec_observation_canary.md) | 观测型 Canary |
| [spec_test_environment_isolation.md](specs/spec_test_environment_isolation.md) | 测试环境隔离 |

## 评估与规则迭代

| 文档 | 说明 |
| --- | --- |
| [spec_enterprise_offline_evaluation.md](specs/spec_enterprise_offline_evaluation.md) | 离线评估 Runner |
| [spec_enterprise_evaluation_dataset.md](specs/spec_enterprise_evaluation_dataset.md) | 离线评估数据层 |
| [spec_enterprise_iteration_evaluation_isolation.md](specs/spec_enterprise_iteration_evaluation_isolation.md) | 迭代与评估数据隔离 |
| [spec_enterprise_autonomous_iteration.md](specs/spec_enterprise_autonomous_iteration.md) | 自主迭代与治理（门禁、审批、灰度、回滚） |
| [spec_enterprise_real_sample_label_governance.md](specs/spec_enterprise_real_sample_label_governance.md) | 真实样本标注治理 |
| [spec_enterprise_real_sample_provenance.md](specs/spec_enterprise_real_sample_provenance.md) | 真实样本 provenance 闭环 |
| [spec_rule_readiness.md](specs/spec_rule_readiness.md) | 租户规则就绪度 |
| [spec_rule_matching_boundaries.md](specs/spec_rule_matching_boundaries.md) | 数值与相邻命中的规则匹配边界 |
| [spec_risk_detection_candidates.md](specs/spec_risk_detection_candidates.md) | 多次命中下的风险检测 |
| [spec_production_rule_baseline_repair.md](specs/spec_production_rule_baseline_repair.md) | 生产规则基线修复 |

## 交付、运维与检索

| 文档 | 说明 |
| --- | --- |
| [production.md](production.md) | 生产化说明：配置、部署、门禁 |
| [backup_restore.md](backup_restore.md) | PostgreSQL 备份与恢复 runbook |
| [codex_test_prompt.md](codex_test_prompt.md) | 全量验证提示词：后端 / PG / 验证子系统 / 前端 / 视觉的完整测试清单 |
| [delivery_verification.md](delivery_verification.md) | 一键隔离镜像构建、审查导出、配套恢复、证据与清理 |
| [build_verification.md](build_verification.md) | BuildKit 缓存、源码/镜像构建凭据、CI 职责与冷/热计时口径 |
| [local_candidate_verification.md](local_candidate_verification.md) | 固定候选的 20/60 分钟本地工程验收、延迟故障与正式发布条件 |
| [spec_production_scale_phase2.md](specs/spec_production_scale_phase2.md) | 数据库迁移、事务、评估持久化与任务重试 |
| [spec_modified_contract_export.md](specs/spec_modified_contract_export.md) | 修改后合同 DOCX 导出 |
| [spec_pdf_export.md](specs/spec_pdf_export.md) | PDF 审查报告导出 |
| [rag.md](rag.md) | LlamaIndex + Milvus 按租户知识检索 |
| [private_holdout.md](private_holdout.md) | 私有 holdout 的准备与受控发布 |
| [spec_contract_verification_v1.md](specs/spec_contract_verification_v1.md) | 合同命题核验 v1：任务、数据与评分契约 |

## 归档

| 目录 | 内容 |
| --- | --- |
| [archive/2026/](archive/2026/) | 67 篇带日期的一次性运行记录：provider 探针、streaming / pilot 实验、verification 各阶段报告、发布候选与验收记录 |

归档文档之间、以及归档文档与有效文档之间的相对链接均已校验可解析。新增运行记录请直接写入 `archive/<年份>/`，不要再放到本目录顶层。

# P0/P1 交付记录

日期：2026-10-03。范围：固定核验任务、隔离环境、公开数据适配、评分与验证。没有接入真实模型推理，也没有改变原在线合同审查的执行行为。

## 交付物

| 内容 | 路径 |
| --- | --- |
| 任务及评分规格 | docs/spec_contract_verification_v1.md |
| 独立领域模型 | app/verification/models.py |
| 官方归档下载与校验 | eval/contract_nli/download.py |
| 数据适配 | eval/contract_nli/dataset.py |
| 分离输入与 gold、重复性审计 | eval/contract_nli/prepare.py |
| 全案例评分与文件校验入口 | eval/contract_nli/scoring.py、score.py |
| 可提交的来源和划分记录 | eval/contract_nli/provenance.json |
| 轻量依赖及哈希锁 | requirements-verification.txt、requirements-verification.lock.txt |
| 环境检查及锁文件再生成 | scripts/check_verification_environment.py、build_verification_lock.py |
| 新核心测试 | tests/verification/ |
| 持续验证 | .github/workflows/ci.yml 的 verification-core job |

## 环境结果

项目 .venv 使用 Python 3.12.13。12 个锁定包均与专用锁文件匹配，pip check 通过。环境验证记录保存于 artifacts/verification/p0-environment.json；专用锁文件重复生成后哈希不变。

另在已有 contract-agent Python 3.12 环境验证旧模块：NLTK backport 十个源文件哈希通过，初次定向测试 47 通过、4 跳过。跳过项需要隔离 PostgreSQL 或 Milvus。该已有环境的 pip check 发现额外 torch 对 setuptools 的要求冲突，因此新核心使用干净 .venv；本次没有修改全局或已有 conda 环境。

完整旧 API 不应使用只安装轻量依赖的 .venv 启动；旧服务继续使用完整后端环境。新核心与旧功能的共同运行由后续集成阶段处理。

## 数据结果

[ContractNLI 官方归档](https://stanfordnlp.github.io/contract-nli/resources/contract-nli.zip)共 65,362,913 字节，SHA-256：e03fc77bbf8b53e2976a250e81d8a294bc3d5e5fb014521e477dee9340d6287b。已保留 LICENSE、TERMS 和原始 README。

| 划分 | 合同数 | 命题案例数 | 支持 | 矛盾 | 未提及 |
| --- | --- | --- | --- | --- | --- |
| train | 423 | 7,191 | 3,530 | 841 | 2,820 |
| dev | 61 | 1,037 | 519 | 95 | 423 |
| dev_smoke | 30 | 510 | 250 | 43 | 217 |

test 有 123 份合同，仅程序化验证结构、哈希、ID 和重复情况，未导出运行输入及答案，也没有用其结果调整模型。

机械审计发现：去空白完全重复组 3 个，其中 1 个跨划分；同来源组 2 个；Jaccard ≥ 0.8 的近重复文档对 20 个，其中 9 个跨划分。完整审计在 data/external/contract_nli/prepared-v1/overlap_audit.json。后续实验需同时说明官方划分结果与去重切片，不宣称所有测试文档均独立。

数据目录已由现有 data/external/ 忽略规则排除出 Git。provenance.json 只保存来源、哈希、划分统计和文档 ID，不含合同正文或逐例标准答案。

## 验证

- 新核心 40 个测试通过：数据损坏、偏移与 Unicode、输入标签隔离、稳定抽样、下载校验、重复文档、评分混淆矩阵、证据 FP/FN、拒答、缺失及无效预测等。
- 与原有编排、RAG、执行完整性和评测语义测试合并执行：91 项中 87 通过、4 项外部服务集成跳过。记录：artifacts/verification/p0-p1-compatibility.xml。
- 新增文件 Ruff 检查通过，compileall 通过，git diff --check 通过。
- 真实 dev_smoke 数据的空预测连通性检查成功：510 个 missing、coverage 0、macro-F1 0、589 个 gold evidence FN，确认缺失输出不会被排除而虚增分数。这是评分器负向验证，不是模型效果实验。
- 新核心测试 XML：artifacts/verification/p1-tests.xml。评分器负向验证：artifacts/verification/p1-missing-output-check.json。
- 远端 CI 尚未运行，未测试真实 LLM、真实数据库/Milvus 或前端端到端流程。

## 已有改动与兼容边界

开始实施时，工作区已有 app/rule_engine.py、app/text_normalize.py、rules/general_commercial/patterns.yaml、tests/test_rule_matching_improvements.py、frontend/playwright.config.ts 等修改，以及风险检测相关新增规格、测试和 outputs。它们未被本次重写或回退。

本次对已有文件的修改限于 README 的新开发线说明、CI 增加独立任务，以及阶段计划状态；其他交付为新增模块、文档、依赖文件和测试。

下一步为 P2：建立完整合同单模型基线。尚未产生准确率提升、协作收益或真实模型费用数据。

# 合同命题核验 v1：任务、数据与评分契约

状态：P0/P1 已实现；P2 离线运行器已实现，真实推理因 API HTTP 401 尚未成功。更新日期：2026-10-03。详见 [P2 说明](../archive/2026/verification_p2_baseline.md)。

## 范围与边界

给定合同原文与一个命题，判断文本是否支持、反驳或未提及该命题，并返回原文证据。这不是判断合同是否违法，也不继承旧风险引擎的 Finding、risk_level 或规则 ID。

允许需要变更的模块从零构建。新核心位于 app/verification，离线数据与评分位于 eval/contract_nli；旧 API、worker、前端和中文规则功能继续保留。新模块不导入旧 app.config、API、NLTK 或数据库依赖。

首个基准为 [ContractNLI 官方数据](https://stanfordnlp.github.io/contract-nli/)。官方许可及条款随准备数据保存，使用时署名：Yuta Koreeda and Christopher D. Manning, “ContractNLI: A Dataset for Document-level Natural Language Inference for Contracts”, Findings of EMNLP 2021。原始数据留在 gitignored 的 data/external，不将整套合同上传到仓库。

## 输入与输出

VerificationInput 包含 case_id、document_id、hypothesis_id、hypothesis、原文 text、全部候选 spans、source_url 和 document_sha256。没有 label、gold evidence 或 annotation_sets。候选 spans 是原文分段，不是标准答案选择的证据。

字符偏移使用 Python Unicode code point 下标，零起点、左闭右开；不做换行或 Unicode 归一化。未来前端 JavaScript 的 UTF-16 下标需要显式转换，不能直接用于包含非 BMP 字符的高亮。

VerificationDecision：

| status | label | evidence_span_ids | 约束 |
| --- | --- | --- | --- |
| completed | Entailment / Contradiction | 非空且唯一 | 证据 ID 必须存在于本任务原文 |
| completed | NotMentioned | 空 | 未提及是正常文本判断 |
| abstained / needs_review / failed | null | 空 | reason 必须非空 |

未知字段、重复证据 ID、布尔值或字符串形式的 span ID 被拒绝。引用原文由程序根据 span ID 从原文截取，不由模型编造。结构验证只能确认引用存在，不能确认引用支持结论；后者由基准标签和后续语义核验衡量。

case_id 使用 contractnli:<document_id>:<hypothesis_id>。GoldLabel 在评测模块单独持有，包含身份、split、label 和 gold evidence_span_ids。模型执行器仅接收 VerificationInput；不提供文件系统读取 gold 的工具。文件分离属于应用接口边界，不等同于操作系统访问控制。

## 数据准备与版本

下载地址固定为官方归档，SHA-256 固定为：

```
e03fc77bbf8b53e2976a250e81d8a294bc3d5e5fb014521e477dee9340d6287b
```

下载命令验证完整归档后才发布文件，并写来源、时间和哈希 receipt；已有手工下载且无 receipt 的文件不伪造下载时间。每个 split 保存原始 member 哈希、输入和 gold 文件哈希及案例清单。哈希保障内部一致性，不是外部签名证明。

准备器读取并验证官方 train/dev/test，检查跨 split 文档 ID 冲突、证据位置、标签完整性和单一标注集合。当前仅导出 train、dev、dev_smoke。test 仅参与机械结构与重复性审计，不打印正文或标签，不导出模型输入；到 P5 冻结协议后再增加测试运行入口。

dev_smoke 选取 30 份文档：按 sha256("contractnli-dev-smoke-v1:" + document_id) 排序后取前 30 个，保留每份文档全部命题。选择不读取标准标签；选择后统计类别覆盖。数量不足或错误地选择非 dev split 会失败。

原文中的近重复检查使用 casefold 后 Unicode 单词 5-shingle 集合的精确 Jaccard，阈值 0.8；另检查去空白后全文哈希与相同 source URL。该启发式不能发现所有语义近重复，报告中的同源和近重复也不自动代表相同答案。保留官方划分用于可比结果，P5 单独报告跨划分重叠切片与其局限。

## 评分定义

以清单中的全部案例为分母，不丢弃失败案例。重复或未知 prediction case_id、输入与 gold 不一致、文件哈希不符直接拒绝评分；缺少某个预测记录计为 missing。可识别 case_id 但输出结构错误或引用不存在，计为 invalid。畸形 JSON 或无法识别 case_id 的记录使整个输入文件失败，避免猜测归属。

- 主指标：三分类 macro-F1，固定对三类取平均。某类 TP、FP、FN 均为零时，该类 F1 记为零。
- Accuracy：正确标签数 / 全部案例数。
- Coverage：合法 completed 数 / 全部案例数。
- Selective accuracy：正确标签数 / 合法 completed 数；没有 completed 时为 null，必须与 coverage 同时展示。
- missing、invalid、abstained、needs_review、failed 均没有预测标签，作为 gold 所属类别的 FN；混淆矩阵保留 NoDecision 列。
- Evidence：仅对 gold 为 Entailment / Contradiction 的案例，比较预测和 gold 的官方 span ID 集合；统计 micro TP/FP/FN、precision、recall、F1 和逐例集合 exact match。无效或未完成预测使用空集合，漏掉的 gold 证据计 FN。
- Evidence-only 指标独立于标签是否正确；另报告 joint_exact_accuracy，要求标签正确且证据集合完全匹配，防止引用正确掩盖错误结论。
- gold 为 NotMentioned 的案例不参与 evidence-only 分母；若错误地预测其他标签，将在分类与 joint 指标扣分。
- 另给出 document_macro_accuracy，每份文档先算准确率再取平均；P5 的置信区间应按文档重采样。

这些是本项目 v1 明确实现的指标，不宣称已逐项复刻论文的全部官方评测协议。后续模型运行再增加 token、耗时、费用和停止原因，当前数据评分器不虚构这些数据。

## 独立环境与命令

新数据与评测核心只使用 Pydantic；测试和静态检查使用 pytest、Ruff。requirements-verification.lock.txt 从已有 dev lock 提取固定依赖及哈希，安装后须通过 pip check。与旧服务环境隔离，避免把已有环境的 torch/setuptools 冲突带入新模块。

以下命令在 E:\Agent 下用 PowerShell 7 执行。首次创建 .venv 时，使用已安装的 Python 3.12；此机器已确认的解释器如下：

```powershell
& C:/Users/14659/anaconda3/envs/contract-agent/python.exe -m venv .venv
& ./.venv/Scripts/python.exe -m pip install --require-hashes -r requirements-verification.lock.txt
& ./.venv/Scripts/python.exe -m pip check
& ./.venv/Scripts/python.exe scripts/check_verification_environment.py
```

该轻量环境只用于新核验模块；启动完整旧 API 仍使用 README 中的完整后端环境。

下载与准备：

```powershell
& ./.venv/Scripts/python.exe -m eval.contract_nli.download
& ./.venv/Scripts/python.exe -m eval.contract_nli.prepare --archive data/external/contract_nli/contract-nli.zip --output data/external/contract_nli/prepared-v1
```

prepare 不覆盖已有输出目录，重复实验时使用新的输出目录名。当前已经生成 prepared-v1，可直接使用。

测试与检查：

```powershell
$taskTemp = Join-Path (Get-Location) ('work/verification-tests-' + [guid]::NewGuid().ToString('N'))
& ./.venv/Scripts/python.exe -m pytest tests/verification --confcutdir=tests/verification --basetemp $taskTemp -q
& ./.venv/Scripts/python.exe -m ruff check app/verification eval/contract_nli tests/verification scripts/build_verification_lock.py scripts/check_verification_environment.py
```

--confcutdir 避免加载旧 tests/conftest.py 的完整 API 和数据库夹具；使用唯一工作区临时目录避免系统 pytest 临时目录权限问题。CI 已新增 verification-core job；远端 CI 需要提交后运行，本次不宣称远端已通过。

评分（predictions.jsonl 由 P2 模型运行器或其他受测系统生成）：

```powershell
& ./.venv/Scripts/python.exe -m eval.contract_nli.score --dataset data/external/contract_nli/prepared-v1/dev_smoke --predictions artifacts/verification/predictions.jsonl --output artifacts/verification/score.json
```

输出报告路径也不允许覆盖。未生成 predictions.jsonl 前不能把这条示例命令当作已有模型效果报告。

## P2 接口

模型执行器以 inputs.jsonl 为唯一案例输入，返回每行一个 VerificationDecision，并独立保存模型版本、Prompt 版本、预算、使用量及运行配置。执行器不得导入或读取 gold.jsonl；评分是运行结束后的独立步骤。

P2 首先建立完整合同基线，显式处理上下文上限与异常，再根据开发集错误分析决定工具和多 Agent 职责。暂不接入原 RiskAgent 或更改前端行为。

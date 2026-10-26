# P3 证据召回诊断与三组对照进度

日期：2026-10-04。本轮完成独立证据审计、预先固定配置的三组运行器、对照结果一致性检查，以及30份开发合同的离线检索诊断。真实三组评测被用户中断，尚未完成，不报告三组质量排名。

## 证据诊断

`eval/contract_nli/retrieval_audit.py`只用于评估，不被模型运行器调用。离线模式先对全部输入执行原有固定检索，再读取独立gold评分；不把标签传给工具，不修改查询或原文。支持train/dev，拒绝在该开发诊断入口读取test。

实际运行模式验证输入、事件、预测、数据与产物哈希，依据原文偏移重建完整片段覆盖。工具返回内容必须逐字匹配原文；引用目标ID本身不算读到正文。利用每次模型请求的消息哈希和会话前缀，确认哪些工具结果进入了最后一次请求。工具最后一步读到文字但未再次调用模型的情况单独统计。

遗漏拆分为：未检索到、工具已返回但未送入最后一次请求、已送入请求但未被引用。该拆分描述证据流转，不等于语义错误的因果归因。请求已提交也不证明供应商实际阅读或成功处理。NotMentioned没有gold证据，不纳入证据召回分母，也不把零证据当作完美召回。

诊断中的额外引用统计包含全部标签（包括误判NotMentioned案例的引用）；既有评分器的证据precision/F1仅在gold为支持或矛盾的案例上计算，两者统计范围不同。

## 固定检索：30份合同、510个命题

使用上一轮策略、16次工具调用和40,000字符预算，没有调整检索参数，没有模型调用。

| 指标 | 结果 |
|---|---:|
| 有标准证据的命题 | 293 |
| 标准证据片段 | 589 |
| 召回标准片段 | 309 |
| 片段micro召回率 | 52.46% |
| 找齐全部标准证据的命题 | 151 / 293（51.54%） |
| 漏检标准片段 | 280 |
| 各合同召回率的平均值 | 58.37% |
| 每例读取的独立原文字符比例均值 | 35.02% |
| 工具调用 / 模型调用 | 5,156 / 0 |

这表明当前词项检索存在明显遗漏，不能把“搜索无结果”直接解释为未提及。弱项包括nda-18、nda-17、nda-12、nda-15、nda-11；各项支持数量不同，完整分母和按命题统计保存在摘要中。本次不根据诊断结果改动正在对照的策略，避免一组使用改进后的配置而另一组仍使用旧配置。

## 真实三组实验及中断状态

运行器为`app/verification/compare_runner.py`。执行前保存protocol：输入顺序前2份合同全部34例，网站1请求模型名`ministral-14b-latest`，顺序为完整原文、固定检索、单Agent。三组同模型、输入、输出上限2048、上下文上限与全局预算；各方案提示词和实际调用模式不同，不宣称完全等成本或因果消融。每6秒至多发送一次，组间同样留出间隔；任何供应商熔断会停止后续组，不轮换网站或密钥。

| 组别 | 状态 |
|---|---|
| 完整原文 | 34/34提交结论，34次模型调用；标签正确22/34，macro-F1 0.5044，证据F1 0.5068，标签及证据集合联合精确正确6/34 |
| 固定检索 | 中断前保存33条：26条提交结论、7条需复核；最后1例没有完整落盘结果，不计作已完成实验 |
| 单Agent | 尚未启动 |

完整原文组所有标准证据均进入请求，但仍有20个标准片段未被引用；在gold含证据的案例中，9例即使材料齐全仍出现标签错误。这提示检索覆盖之外还存在判断与选证问题，不能预设只增加检索或Agent数量就能解决。

中断后exec会话已不存在，`Get-Process python`未发现Python进程。本轮没有重新发送API请求。保留原始manifest的running状态作为中断现场，另外写入`interruption.json`；最后一个在途请求的服务端执行、token及计费未知，不当作零。不能将33条部分结果与34条完整结果直接排名。

`eval/contract_nli/compare_runs.py`为完成或因供应商熔断而停止的实验提供独立评分和证据审计，检查冻结配置、同一模型、同一案例集合、代码快照哈希及运行顺序；会拒绝当前仍标记running的中断实验。跨进程断点恢复尚未实现，后续需保留已完成结果、显式记录补跑和未知调用，而非覆盖原记录。

## 复现与产物

```powershell
# 离线固定检索诊断：0模型调用，输出目录必须不存在
& ./.venv/Scripts/python.exe -m eval.contract_nli.retrieval_audit --dataset data/external/contract_nli/prepared-v1/dev_smoke --output artifacts/verification/recall-new

# 新的三组完整实验；不是本次中断运行的续跑命令
& ./.venv/Scripts/python.exe -m app.verification.compare_runner --inputs data/external/contract_nli/prepared-v1/dev_smoke/inputs.jsonl --output artifacts/verification/comparison-new --site 1 --model ministral-14b-latest --documents 2

# 仅对完成或供应商熔断终止的实验分析
& ./.venv/Scripts/python.exe -m eval.contract_nli.compare_runs --dataset data/external/contract_nli/prepared-v1/dev_smoke --experiment artifacts/verification/comparison-new --output artifacts/verification/comparison-new-analysis
```

本地记录位于`artifacts/verification/p3-fixed-recall-dev30-20261004/`、`p3-compare-dev2-site1-20261004/`及`p3-compare-dev2-full-analysis-20261004/`、`p3-compare-dev2-full-evidence-20261004/`。可提交汇总：[p3_retrieval_diagnostics_20261004.json](../../../eval/contract_nli/results/p3_retrieval_diagnostics_20261004.json)。合同原文、会话和逐例错误摘录保持Git忽略。

核验模块157项测试通过，新增12项验证请求前保存配置、跨组熔断、三组输入一致、消息哈希重建、最后一步工具结果未提交、分页覆盖、伪造原文拒绝、gold隔离和中断状态拒绝等。Ruff通过，未运行远端CI或旧平台全套服务集成。

下一步先实现显式恢复记录并补齐本次固定检索、单Agent两组，不重跑完整原文组。完成可比对照后，再改进检索排序、查询和证据完整性检查，并以新版本验证收益。P2完整30份模型基线和P4多Agent仍未验收。

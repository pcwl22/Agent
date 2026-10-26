# 控制器全文覆盖与公开合同复验

后续模型范围于2026-10-12按用户要求更新为DeepSeek、Qwen、GLM、Grok、Gemini；本页末尾原定Small基线计划改为从五系列选择。本文实测记录保留。见 [最新模型范围](model_test_scope_2026-10-12.md)。

2026-10-10完成。针对上一批6例均未读完合同的问题，新增显式协议 `controller-covered-v1`，对应实现版本 `controller-covered-coordinate-decision/v1`。原默认bound-v5、生产合同审查入口和已有冻结结果保持原样。

## 本次改动

控制器按原文顺序执行有界read_document，本合同的读取区间为[0,8000)、[8000,16000)、[16000,22109)。这些是本地文档工具调用，不消耗模型请求，也不属于模型自主检索。工具预算、返回字符限额、期限、引用可见性仍生效；无法完成准备时不会把未读文本伪装成已读文本。

新增controller_source_view从实际返回的原文区间合并覆盖，仅映射已完整返回的span，补全跨分段边界的span身份。视图重复已读来源，不供应标签或语义判断；模型收到完整来源后只能提交decision或review，不能请求新工具。明确允许真实歧义复核，未强迫模型输出标签。正向判断必须经过完整来源覆盖、已读span、逐字引文、重复ID和可选成对位置检查；原始参数完整保留。

核心实现：[controller_coverage.py](../../../verification/controller_coverage.py)。通用Agent只增加默认关闭的准备钩子，阶段Provider只增加默认仍为evidence的初始schema选择，旧协议提示及本地决策门禁不变。

原生拒绝增加 `native-rejection-structure/v1` 记录，使用固定原因词和布尔值/数量区分结束标记、混合正文、函数数量、函数对象、函数类型、函数身份、参数类型。诊断不保存正文、函数名或arguments；凭据回显在诊断前拒绝。本批没有发生NATIVE_ACTION_REJECTED，功能由离线恶意/异常结构测试验证，不能声称已经定位旧批的完整拒绝响应。

## 冻结验证

同一网站1 `mistral-small-latest` 请求别名，同一已观察ContractNLI dev合同13前6个命题：nda-1/10/11/12/13/15。逐案例原文、命题、config和settings与上一批逐项一致，发送前冻结源码及队列，不读gold挑样本。保持并发1、每请求一次尝试、10秒间隔、60秒请求超时、1536输出tokens及原有有限预算/停止保护。新协议正常路径每例有一次终态响应，不修复、重试或补跑失败动作。

离线构造首例请求估算110,577 bytes，低于131,072上下文预检上限；这不是实际token数量或模型上游容量认证。原文、每段引用映射及合并视图会重复来源，增加请求体；所有开销仍进入上下文及token预留检查。

681项完整核验回归通过，覆盖旧协议、预算、限流、账本、跨边界span、控制器准备及视图篡改拒绝、非法引文/位置/字段、预算或上下文不足时零模型请求、gold隔离和固定分母评分。

## 真实结果

收集111.296秒结束，6次请求、6项usage均已知；已知输入181,729、输出1,673 tokens，金额未知。新增目录GET0、未知在途0、全局服务停止0、未执行案例0、复核/裁决角色请求0。

| 命题 | 本地读取 / 模型请求 | 提交全文 | 终态 / gold |
| --- | --- | --- | --- |
| nda-1 | 3 / 1 | 是 | completed：Contradiction；gold Entailment |
| nda-10 | 3 / 1 | 是 | failed：INVALID_AGENT_ACTION；gold NotMentioned |
| nda-11 | 3 / 1 | 是 | failed：INVALID_AGENT_ACTION；gold NotMentioned |
| nda-12 | 3 / 1 | 是 | failed：INVALID_AGENT_ACTION；gold Entailment |
| nda-13 | 3 / 1 | 是 | failed：INVALID_AGENT_ACTION；gold Entailment |
| nda-15 | 3 / 1 | 是 | completed：Contradiction；gold Entailment |

六例实际提交给模型的来源覆盖均为22,109字符，全文覆盖6/6；合法判断2/6，标签正确0/6，标签与证据集合联合精确正确0/6。两项有判断案例的准确率也为0。支持案例证据微平均F1为0.125，精确集合匹配0/4。该切片没有gold Contradiction，不能代表三类均衡或多合同效果。

两个completed引用均通过逐字引文与来源可见性，但其语义标签错误：nda-1引用90/91，gold证据为90/93/94；nda-15引用62/63，gold证据为113。引用身份正确不等于命题正确，也不证明证据完整。两项使用普通span_id/quote，没有提供可选start/end，本批没有新增模型位置字段正确性的实测证据。

四项失败都收到一个合法原生函数封装，原始arguments中的answer内又出现answer层，导致本地判定对象无法取得必需的outcome，Pydantic重放为union_tag_not_found。例如期望形状为`{"kind":"decision","answer":{"outcome":...}}`，实测为`{"kind":"decision","answer":{"answer":...}}`。nda-10更深层还出现重复decision包装及像8705/8834/9047这样的未知span ID。没有删除包装、猜测命题标签或重写引用；正式评分仍为failed。

这些是原始参数的结构证据，不认证错误究竟由模型还是网关转换产生。请求strict schema与保存到的响应不一致；强制函数封装成功仍不保证内部参数符合schema。

## 审计、边界与下一项

首次离线审计和独立重算的summary、score、diagnostics完全一致，审计模型调用0。重放逐请求提示/schema、控制器step=0本地读取、预算、合并来源映射、跨边界可见性、原生参数、终态、精确引用、位置检查、账本及请求间隔，完成后才读取gold。1,856份历史产物哈希保持不变；归档、公开摘要及新增代码共432份文件的凭据扫描0命中。

公开结果：[controller_covered_contract_pilot_20261010.json](../../../eval/contract_nli/results/controller_covered_contract_pilot_20261010.json)。完整产物：`artifacts/verification/controller-covered-contract-pilot-20261010/`。原始参数错误离线诊断也保存在该目录，没有新增诊断请求。

上一批全文覆盖0/6、合法判断0/6，本批为6/6和2/6；两批是独立时间的开发执行，准备流程、提示/schema及诊断记录一起变化，不能把差异归为单一因素的因果收益。虽然请求从13降到6，已知输入tokens从127,932增加到181,729，且上一批有2项usage未知，因此不能宣称节省token或费用。没有角色参与，不能计算多Agent收益。

本步完成了控制器全文准备和拒绝诊断，长合同初稿的质量门禁仍未通过。下一项先用同Small、同6例的简单全文JSON基线独立诊断基本标签能力，再决定如何简化终态输出契约或调整模型；始终保留原文引用、位置、未知字段及失败分母检查，不继续叠加未经验证的协作角色。默认和P4/P5效果门禁不升级。

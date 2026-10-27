# 企业自主迭代评估数据隔离规格

状态：第一阶段已实施

## 不可变边界

- 不修改 `app/agent.py` 合同审查核心。
- 候选生成证据属于训练数据，不能同时作为该候选的质量门禁真值。
- 无法证明与候选证据独立的 tenant real sample 必须 fail closed，不计入硬门禁。

## I1 同源识别与排除

1. 候选证据身份由 `example_fingerprints`、`source_refs` 组成；旧候选缺少 fingerprint 时必须
   从已脱敏 examples 重新计算。
2. 真实样本若任一内容 fingerprint 与候选 example fingerprint 相同，必须排除并记录
   `candidate_fingerprint_overlap`。
3. 真实样本若任一 `source_ref` 与候选 `source_ref` 相同，必须排除并记录
   `candidate_source_ref_overlap`。
4. 没有服务端生成的 fingerprint/source ref provenance 的真实样本，即使文本未直接重合，也
   不能证明独立，必须以 `unverified_provenance` 排除。
5. 内置确定性 regression cases 不来源于 tenant feedback，继续作为独立基础集。

## I2 Dataset identity

每次 iteration 的 evaluation artifact 必须固化：

- identity schema；
- 内置、观察到的 real、纳入 real、排除 real 和总纳入 case 数；
- 按排除原因汇总的计数；
- 候选证据摘要；
- 全部 real sample inventory root；
- 最终纳入数据集 root/fingerprint digest。

Identity 不保存合同正文或 source ref 明文。样本新增、删除、标签、正文或 provenance 变化必须
改变 root，以支持审批审计与后续复现。

## I3 质量门禁

1. baseline 与 candidate 必须使用完全相同的过滤后 case list。
2. `minimum_cases` 只能按纳入 case 数计算；排除样本不能凑足门槛。
3. 过滤后少于服务端 `min_cases` 时 iteration 必须进入 `blocked`，不得等待审批或晋级。
4. Dataset identity 必须进入 evaluation artifact SHA-256 覆盖范围。

只有同时满足以下条件的 tenant real sample 才能进入硬门禁：

- `split` 为 `validation` 或 `holdout`；
- `label_provenance.status=verified`；
- `label_provenance.policy=complete`；
- `derived_from_prediction=false`；
- 服务端 provenance fingerprint/source ref 有效且与当前候选训练证据无重合。

其余样本分别使用稳定原因码 `non_evaluation_split`、`unverified_labels`、
`incomplete_labels`、`prediction_derived_labels`、`unverified_provenance`、
`invalid_provenance` 或候选重合原因排除。排除数量进入公开 dataset identity，但正文和
source ref 明文不得进入公开 iteration 响应。

## I4 Real sample provenance 持久化

`RealSampleItem` 持久化服务端生成的 `example_fingerprints`、`source_refs`、
`provenance_schema=real-sample-provenance/v1` 和正整数 `provenance_version`。请求体不能覆盖
这些字段；手工样本由服务端从脱敏正文生成 fingerprint，feedback 样本直接复用
`protect_examples` 产生的 fragment fingerprints 与安全 source refs。正文更新时必须重新计算
fingerprint。旧样本因缺少 fingerprint/source ref 默认按 `unverified_provenance` 排除，不得为了
维持 case 数量而隐式信任。

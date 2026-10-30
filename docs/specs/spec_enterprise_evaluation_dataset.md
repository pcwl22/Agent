# 企业级离线评估数据层规格

状态：实施中

## 不可变边界

- 不修改 `app/agent.py`；`eval/run_eval.py` 已迁移为 enterprise_v1 默认 runner。
- 不把当前规则或模型输出反向写成真实合同的真值标签。
- 不在评估索引中复制 `tests/fixtures/contracts/real/` 的合同正文；真实语料通过项目根目录相对路径引用。人工标注源只保留复核所需的最小证据摘录或缺失检查词表。

## E1 Suite 与版本

1. 企业评估数据位于 `eval/suites/enterprise_v1/`，由 `manifest.json` 声明 schema、版本、标签政策、artifact 路径、数量和 SHA-256。
2. JSONL 每行是一条独立记录，UTF-8 编码，按稳定 case ID 排序；重复生成必须得到字节级相同结果。
3. 所有记录必须包含 `case_id`、`split`、`label_policy`、`contract_type`、`review_perspective`、`risk_tags` 和 `source`。

## E2 Complete-label regression split

1. regression split 的 complete-label 部分固定迁移现有 5 个 curated cases 和 45 个 deterministic synthetic cases，共 50 条；另有 E3 定义的 20 条 partial-label 真实正例。
2. `label_policy=complete` 表示 `expected_rule_ids` 是正例，`must_not_hit` 是显式重点负例，未列出的活动规则同样按负例处理；任何 unexpected hit 都是回归失败。
3. curated cases 只引用 `samples/` 相对路径，不复制文件正文；synthetic cases 可以内嵌由项目确定性生成器产生的非真实文本。
4. 迁移必须保持现有文件名、正文、期望规则和禁止命中规则一致，不能以当前运行结果修改标签。

## E3 Partial-label real-positive regression

1. `eval/annotations/real_positive_labels.json` 保存 20 条经过逐份原文复核的真实正例，恰好覆盖此前缺少企业评估正例的 20 条活动规则。
2. 每条标注只声明一个人工确认的 `expected_rule_id`，使用 `label_policy=partial`；未列出的规则语义为 unknown，不得据此产生负例或误报统计。
3. 标注必须记录真实 fixture 相对路径、精确证据摘录，或对 presence 规则记录全文缺失检查词表；构建器验证文件边界、证据存在性/缺失性、文件 SHA-256、字节数和规则清单完整性。
4. `review.method=manual_source_review` 且 `derived_from_prediction=false`。当前规则命中、LLM 输出和候选扫描只能帮助定位合同，不得决定或自动写入正例标签。
5. 生成的 `cases.jsonl` 只保存证据定位信息和证据 SHA-256，最小证据摘录仅存在于人工标注源中，避免复制整份合同正文。

## E4 Partial/unlabeled smoke split

1. smoke split 必须覆盖 `tests/fixtures/contracts/real/` 当前全部 250 个文件。
2. `label_policy=partial_unlabeled`（加载后规范化为 `unlabeled`）且 `label_status=unlabeled`，`labels=null`；记录不得包含 `expected_rule_ids`、`must_not_hit`、observed hits、prediction 或模型输出。
3. 每条 smoke 记录只保存项目根目录相对路径、文件格式、字节数、内容 SHA-256、基于文件名的合同类型、固定中立审查视角和空风险标签。
4. smoke split 仅用于解析、路由、性能和崩溃回归；没有人工标签前不得计算准确率、召回率或作为自主升级质量真值。

## E5 数据供应链

1. `scripts/build_enterprise_eval_suite.py` 是确定性构建器；默认写入 artifact，`--check` 只比较期望内容与磁盘内容并在漂移时失败。
2. manifest 必须记录两个 JSONL artifact 的行数和 SHA-256，测试同时验证路径集合、哈希、数量和标签隔离。
3. fixture 新增、删除、改名或内容变化必须显式重建 suite 并经过代码审查，避免测试语料无声漂移。

## E6 验证

- 数据 schema、唯一性、稳定排序和 manifest digest 校验。
- 5 curated + 45 synthetic 与现有评估源逐字段一致性校验。
- 250 个 smoke 引用与文件系统一一对应，并验证无正文、无伪真值、无模型输出。
- 离线 runner 必须保持 70/70 回归通过，并报告 40/40 活动规则具有真实或既有正例保护、零正例规则为 0。

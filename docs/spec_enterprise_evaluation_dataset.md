# 企业级离线评估数据层规格

状态：实施中

## 不可变边界

- 不修改 `app/agent.py`；`eval/run_eval.py` 已迁移为 enterprise_v1 默认 runner。
- 不把当前规则或模型输出反向写成真实合同的真值标签。
- 不在评估索引中复制 `tests/fixtures/contracts/real/` 的合同正文；真实语料只能通过项目根目录相对路径引用。

## E1 Suite 与版本

1. 企业评估数据位于 `eval/suites/enterprise_v1/`，由 `manifest.json` 声明 schema、版本、标签政策、artifact 路径、数量和 SHA-256。
2. JSONL 每行是一条独立记录，UTF-8 编码，按稳定 case ID 排序；重复生成必须得到字节级相同结果。
3. 所有记录必须包含 `case_id`、`split`、`label_policy`、`contract_type`、`review_perspective`、`risk_tags` 和 `source`。

## E2 Complete-label regression split

1. regression split 固定迁移现有 5 个 curated cases 和 45 个 deterministic synthetic cases，共 50 条。
2. `label_policy=complete` 表示 `expected_rule_ids` 是正例，`must_not_hit` 是显式重点负例，未列出的活动规则同样按负例处理；任何 unexpected hit 都是回归失败。
3. curated cases 只引用 `samples/` 相对路径，不复制文件正文；synthetic cases 可以内嵌由项目确定性生成器产生的非真实文本。
4. 迁移必须保持现有文件名、正文、期望规则和禁止命中规则一致，不能以当前运行结果修改标签。

## E3 Partial/unlabeled smoke split

1. smoke split 必须覆盖 `tests/fixtures/contracts/real/` 当前全部 250 个文件。
2. `label_policy=partial_unlabeled`（加载后规范化为 `unlabeled`）且 `label_status=unlabeled`，`labels=null`；记录不得包含 `expected_rule_ids`、`must_not_hit`、observed hits、prediction 或模型输出。
3. 每条 smoke 记录只保存项目根目录相对路径、文件格式、字节数、内容 SHA-256、基于文件名的合同类型、固定中立审查视角和空风险标签。
4. smoke split 仅用于解析、路由、性能和崩溃回归；没有人工标签前不得计算准确率、召回率或作为自主升级质量真值。

## E4 数据供应链

1. `scripts/build_enterprise_eval_suite.py` 是确定性构建器；默认写入 artifact，`--check` 只比较期望内容与磁盘内容并在漂移时失败。
2. manifest 必须记录两个 JSONL artifact 的行数和 SHA-256，测试同时验证路径集合、哈希、数量和标签隔离。
3. fixture 新增、删除、改名或内容变化必须显式重建 suite 并经过代码审查，避免测试语料无声漂移。

## E5 验证

- 数据 schema、唯一性、稳定排序和 manifest digest 校验。
- 5 curated + 45 synthetic 与现有评估源逐字段一致性校验。
- 250 个 smoke 引用与文件系统一一对应，并验证无正文、无伪真值、无模型输出。
- 原有离线 runner 继续保持 50/50 回归通过。

# 企业离线评估 Runner 规格

状态：实施中  
范围：`eval/` 离线规则评估与 CI 质量门禁  
冻结边界：不得修改 `app/agent.py`。

## 1. 目标

离线评估必须是版本化、可复现、可切片和机器可消费的发布证据。Runner 应支持公开与
私有 suite，生成稳定 dataset SHA-256、逐用例指标、micro/macro 汇总、切片指标、人工
复核队列和 JSON report，并可由 CI 根据 suite 中的质量门禁决定退出码。

## 2. Suite manifest

仓库中的文本必须在所有支持平台上以 LF 检出。评估制品按源文件原始字节计算摘要，因此
`.gitattributes` 必须保证文本夹具和生成的 JSON/JSONL 在 Windows、Linux 上字节一致，
DOCX 等二进制夹具不得参与文本转换。换行修复会改变制品摘要，必须提升 suite 版本，不能
在已有版本下直接替换摘要锁。

版本化 suite 使用以下顶层结构：

```json
{
  "manifest": {
    "schema_version": "contract-agent-eval-suite/v1",
    "suite_id": "public-regression",
    "version": "2026.07.10",
    "label_policy": "complete",
    "dataset_sha256": "<canonical cases sha256>",
    "samples_root": "../samples",
    "quality_gates": {
      "min_micro_recall": 1.0,
      "min_micro_precision": 1.0,
      "max_must_not_violations": 0,
      "max_failed_cases": 0
    }
  },
  "cases": []
}
```

`dataset_sha256` 只覆盖 canonical JSON `cases` 数组，采用 UTF-8、键排序和无多余空白的
确定性序列化。Runner 必须拒绝声明摘要与实际数据不一致的 suite。现有无 manifest 的
`eval/eval_set.json` 仅作为显式指定时的 legacy suite 兼容入口；默认入口使用
`eval/suites/enterprise_v1/manifest.json`，report 必须记录实际 artifact SHA-256。

公开和私有 suite 均不得把合同全文复制到 JSON report。私有 suite 不输出 case ID、
文件名、标签、命中明细、suite 标识、dataset digest 或 artifact/source 元数据，只贡献
聚合计数与指标；`--private-suite` 可以重复指定并与公开 suite 一起汇总。私有 case 不进入
report 的逐 case、review queue 或切片明细；私有质量门禁失败只暴露失败数量，不暴露具体
suite 或阈值。公开 suite 仍保留可复现所需的版本和 dataset identity。

## 3. 用例与标签策略

用例支持：

- `id` 或兼容字段 `file`；
- `text` 或相对 `samples_root` 的 `file`；
- `expected_rule_ids`；
- `must_not_hit`；
- `label_policy`，可覆盖 suite 默认值；
- `contract_type`，省略或为 `auto` 时自动识别；
- `perspective`，默认 `neutral`；
- `risk`/`risk_level`，默认 `unspecified`；
- `split`，默认 `test`。

标签策略：

- `complete`：标签被认为完整。未在 expected/must-not 中出现的命中属于 false positive，
  计入 precision 并使该 case 失败。
- `partial`：标签只覆盖已裁决集合。未标注命中属于 unknown，不计 false positive、不使
  case 失败，只写入 `review_queue`。
- `partial_unlabeled`：没有裁决标签的 smoke 数据。必须执行解析、路由和规则推理并统计
  成功率、错误和延迟，但不得进入 precision/recall、review queue 或发布质量真值。
- `must_not_hit` 在两种策略中都是已裁决 false positive；任何 violation 都是硬失败。

`expected_rule_ids` 与 `must_not_hit` 不得重叠。

## 4. 指标

逐 case 输出：hits、matched、missed、violations、unexpected、recall、precision、passed。

- `TP = expected ∩ hits`
- `FN = expected - hits`
- `must_not violations = must_not ∩ hits`
- complete `FP = violations + unexpected`
- partial `FP = violations`
- recall 在无 expected 标签时定义为 1.0
- precision 在无已裁决预测时定义为 1.0

汇总同时输出：

- micro recall / precision：先汇总 TP/FN/FP 再计算；
- macro recall / precision：逐 case 指标算术平均；
- case 总数、通过/失败数；
- missed、false positives、must-not violations、complete unexpected 和 review queue 数量。

相同汇总必须按 `contract_type`、`perspective`、`risk`、`split` 分组输出。

## 5. 质量门禁与 CLI

CLI：

```powershell
python -m eval.run_eval
python -m eval.run_eval --suite eval/eval_set.json --output artifacts/eval-report.json
python -m eval.run_eval --suite public.json --private-suite private.json --mode release --fail-on-gate
```

参数：

- `--suite`：公开 suite，默认 `eval/suites/enterprise_v1/manifest.json`；
- `--private-suite`：可重复指定；
- `--mode`：`development`（默认）、`release` 或 `production`；
- `--output`：JSON report 路径，`-` 表示输出 JSON 到 stdout；
- `--fail-on-gate`：质量门禁失败时退出码为 1；未指定时评估问题仍写入 report，但命令
作为观测任务返回 0；suite/配置/执行错误始终返回 2。

`development` 保持原有本地兼容性，不要求配置私有数据。显式 `release` 或 `production`
采用 fail-closed：必须成功加载至少一个私有 suite，且私有 suite 合计至少包含一个
`complete` 完整标注 case；缺少路径、文件不可读、manifest/SHA 无效、仅有 `partial` 正例或
只有 unlabeled smoke 时均返回退出码 2，
且不生成候选报告。`eval.baseline evaluate/gate` 使用同一 `--mode` 契约；其单个私有路径可由
`--private-holdout` 或 `PRIVATE_HOLDOUT_PATH` 提供。

未声明 `quality_gates` 时使用严格默认门禁：micro recall/precision 均为 1.0、must-not
violations 为 0、failed cases 为 0。partial unexpected 默认不进入失败门禁。

report 的 `rule_coverage` 必须区分两类覆盖缺口：`zero_positive_rules` 表示公开完整标注集
中没有正例的启用规则；`unprotected_rules` 进一步表示该规则连规则内嵌 `examples` 微用例也
没有。`development` 仅报告缺口，并将 `release_gate_enforced` 设为 `false`；`release` 和
`production` 将其设为 `true`，且要求 `unprotected_rules` 数量为 0，否则顶层 gate 增加
`max_unprotected_rules` 失败项。不得使用当前模型预测结果自动补写完整标签。

默认命令运行 enterprise_v1 的 50 个完整标注回归用例、20 个真实合同人工部分标注正例和
250 个 reference-only smoke 用例；显式指定 legacy `eval/eval_set.json` 时仍兼容追加 45 个 deterministic synthetic
用例，版本化 suite 不得重复追加 synthetic case。

## 6. 验收标准

- dataset digest 对对象键顺序稳定，数据篡改会被拒绝；
- complete unexpected 计 FP 并失败；
- partial unexpected 只进入 review queue；
- must-not violation 始终失败；
- micro/macro 与四类切片指标正确；
- JSON report 不包含 case 正文；
- 私有 suite 不输出 case ID、文件名、标签和命中明细，只贡献聚合指标；
- release/production 缺少、损坏或没有完整标注的私有 holdout 时 fail closed；
- release/production 存在完全无保护的启用规则时质量门禁失败；
- 默认 development 模式在没有私有 holdout 时继续可用；
- unlabeled smoke 不进入准确率指标，并输出成功/失败、延迟和合同类型覆盖；
- CLI 四个参数可组合，`--fail-on-gate` 退出码正确；
- `python -m eval.run_eval` 默认入口保持可用。

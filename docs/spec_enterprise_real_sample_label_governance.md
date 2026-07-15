# 企业真实样本标注治理规格

## 1. 范围与边界

- 本阶段治理真实评估样本的标签身份、并发校验、maker-checker 和 holdout 可见性。
- 不修改 `app/agent.py`，不改变合同审查核心行为。
- 继续使用 PostgreSQL `real_eval_samples.payload` JSONB，不新增 migration。
- 本规格扩展 `real-sample-provenance/v1`，兼容既有 payload，并对不完整历史数据 fail closed。

## 2. 标签快照身份

每个 `RealSampleLabelProvenance` 必须包含：

- `label_fingerprint`：当前脱敏正文和标签集合的服务端 SHA-256 身份；
- `labeled_by`：产生当前标签快照的认证 actor；
- `labeled_at`：产生当前标签快照的 UTC 时间；
- 既有 `verified_by`、`verified_at` 继续表示独立验证者和验证时间。

指纹输入固定为规范 JSON：

```json
{
  "expected_rule_ids": ["排序、去重后的规则 ID"],
  "must_not_hit": ["排序、去重后的规则 ID"],
  "redacted_text_sha256": "规范化脱敏正文的 SHA-256"
}
```

正文先经过 DLP 脱敏，再折叠空白。标签 ID 去除首尾空白、空值、重复项并排序。
因此标签顺序和重复项不改变指纹，正文或有效标签集合改变必须改变指纹。

## 3. 创建、转换与历史兼容

1. 手工创建样本时，服务端必须从 `ActorContext` 写入 `labeled_by/labeled_at`，并计算
   `label_fingerprint`；客户端不能提交这些治理字段。
2. feedback 转样本同样记录触发转换的 actor，但保持
   `train/partial/provisional/feedback/derived_from_prediction=true`，不得直接验证。
3. 历史 payload 缺少 fingerprint 时，由服务端根据当前脱敏正文和标签确定性补算。
4. 历史 payload 缺少 `labeled_by/labeled_at` 时不得推断独立标注者；原 verified 状态必须
   降级为 provisional，并清除 verifier，避免绕过 maker-checker。

## 4. 验证协议

`POST /evaluation/real-samples/{sample_id}/verify`：

1. 仍要求 `evaluation_curator/system_admin` 角色和 `evaluation:verify` scope。
2. 请求必须提交 64 位小写 SHA-256 `expected_label_fingerprint`，缺失或格式错误返回 422。
3. 请求指纹与服务端当前指纹不一致返回 409，且不得改变样本。
4. `labeled_by` 缺失、标签为空或 `derived_from_prediction` 不是明确 false 时返回 409。
5. verifier 与 `labeled_by` 相同返回 409；maker 与 checker 必须为不同认证主体。
6. 成功后只允许进入 validation 或 holdout，并保留当前 fingerprint 与标注者信息。
7. PostgreSQL 写入必须在同一事务内按 `sample_id + expected_label_fingerprint` 条件更新；
   校验后发生 PATCH 时条件写入失败并返回 409，禁止先读后无条件覆盖。

## 5. 编辑失效规则

- PATCH 正文、`expected_rule_ids` 或 `must_not_hit` 的有效值实际改变时：
  - 重算 fingerprint；
  - 当前 actor 成为新的 `labeled_by`，记录新的 `labeled_at`；
  - 清除 `verified_by/verified_at`；
  - split 降级为 quarantine；
  - source 变为 manual，derived_from_prediction 变为 false；
  - 有标签为 partial/provisional，无标签为 unlabeled/unlabeled。
- 提交与当前规范值相同的正文或标签不触发失效。
- `expected_rule_ids` 与 `must_not_hit` 必须互斥；创建、局部编辑合并后的最终状态和历史
  payload 加载均拒绝同一规则同时作为正例与显式负例。
- 只修改 name 或 source_label 不改变 fingerprint、标注者或 verified 状态。
- name/source_label PATCH 只合并展示字段，不回写读取时的整份旧 payload，避免覆盖并发完成的
  verify；正文/标签 PATCH 使用原 fingerprint CAS，冲突返回 409。

## 6. Holdout 隔离

- `GET /evaluation/real-samples`：只有 `evaluation_curator` 或 `system_admin` 可看到 holdout；
  其他主体必须由后端过滤。
- `GET /evaluation/real-samples/summary`：只返回 verified validation 的逐案例结果，绝不返回
  holdout、train 或 quarantine 明细。
- `GET /evaluation/summary` 与 `POST /evaluation/runs`：仪表盘和趋势只消费 verified
  validation，不能混入 holdout 逐案例结果。
- `GET /evaluation/holdout-summary`：仅 evaluation curator/system admin 且具备
  `evaluation:verify` scope 时可调用，只返回聚合指标，不返回样本 ID、标签或逐案例结果。
- 其他离线评估入口是否消费 holdout 维持既有语义，本阶段不扩大接口暴露范围。

## 7. 原子审计

PostgreSQL 中真实样本的创建、编辑、独立验证和删除必须与审计事件在同一事务提交。租户
审计链无法追加时，业务变更回滚并返回 HTTP 503。评估运行的创建和重置同样属于发布证据，
采用相同约束。本地 JSON/InMemory 仅保留 best-effort 审计，不作为生产治理后端。

## 8. TDD 验收

- 指纹对标签顺序和重复项稳定，对正文或有效标签变化敏感。
- 创建与 feedback 转换记录认证 actor、UTC 时间和服务端指纹。
- verify 覆盖缺指纹、错误指纹、同一 maker/checker、独立 checker 成功。
- PATCH 覆盖正文/标签失效、相同值不失效、展示字段不失效。
- verify 与正文/标签 PATCH 交错时 CAS 拒绝陈旧写入；name-only PATCH 与 verify 交错时保留验证状态。
- 普通用户列表看不到 holdout，curator/admin 可见。
- real-samples summary 只包含 verified validation。
- 历史 verified payload 缺少标注者时 fail closed。

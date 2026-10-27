# 企业真实评估样本 Provenance 最小闭环规格

## 边界

- 不修改 `app/agent.py` 或自主迭代服务。
- 本阶段沿用 PostgreSQL JSONB payload，不新增 migration 和 revision CAS。
- 已有 `example_fingerprints`、`source_refs`、`provenance_schema`、
  `provenance_version` 字段继续兼容。

## P1 样本状态

每个 `RealSampleItem` 必须包含：

- `split`: `quarantine | train | validation | holdout`
- `label_provenance.policy`: `unlabeled | partial | complete`
- `label_provenance.status`: `unlabeled | provisional | verified`
- `label_provenance.source`: `manual | feedback | legacy_unknown`
- `label_provenance.derived_from_prediction`: `true | false | null`
- `label_provenance.verified_by`、`verified_at`

旧 payload 缺少这些字段时按 fail-closed 兼容：split 为 `quarantine`；有标签时为
`partial/provisional/legacy_unknown/null`，无标签时为
`unlabeled/unlabeled/legacy_unknown/null`，不得自动成为 verified。

## P2 创建与转换

1. 手工创建只能由服务端生成 provenance，固定进入 `quarantine`。
2. 手工样本有标签时为 `partial/provisional/manual/false`，无标签时为
   `unlabeled/unlabeled/manual/false`。
3. 创建请求不得接受客户端声明的 split、label provenance、fingerprints 或 source refs。
4. feedback 转样本固定为 `train/partial/provisional/feedback/true`，并保留 DLP 生成的
   fingerprints 和 content-free source refs。

## P3 验证与失效

1. `POST /evaluation/real-samples/{sample_id}/verify` 只允许
   `evaluation_curator/system_admin + evaluation:verify`。
2. verify 只能选择 `validation` 或 `holdout`，成功后设置
   `complete/verified` 并记录认证 actor 与 UTC 时间。
3. `derived_from_prediction` 不是明确 `false` 时 fail closed，feedback 或 legacy_unknown
   样本不能直接验证。
4. PATCH 修改正文或任一标签后必须清除 verifier，降级为
   `quarantine`；有标签为 `partial/provisional`，无标签为
   `unlabeled/provisional`。人工修改后的来源为 `manual`，
   `derived_from_prediction=false`。
5. 只修改名称或展示 source label 不改变验证状态。

## P4 Capability

`GET /auth/me` 新增 `evaluation_verify`，仅当主体具有
`evaluation_curator` 或 `system_admin` 角色，并具有 `evaluation:verify` scope 时为 true；
`*` 仍是本地与 legacy 管理员兼容通配。

## TDD 验收

- 旧 payload 安全归一化且不自动 verified。
- 客户端伪造 verified/holdout 字段返回 422。
- feedback 转换保留 refs/fingerprints，并固定为 prediction-derived train 数据。
- verify 覆盖 role-only、scope-only、合法 curator 和 prediction-derived 拒绝。
- 正文/标签修改使 verified 状态失效，名称修改不失效。
- capability 与实际 verify 路由使用同一角色和 scope。

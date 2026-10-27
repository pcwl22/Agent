# 企业合同审查 Agent 执行完整性规格

## 1. 范围与兼容边界

- 保留 `ContractReviewAgent.review(data, filename, *, use_span_extraction,
  review_perspective)` 公开签名。
- 保留 `agent.rule_engine` 属性、既有 trace step 名和“规则护栏 + LLM 补充”流水线。
- 不恢复 CUAD/span extraction 生产路径，不把候选生成、审批或发布逻辑放入核心 Agent。
- 新报告 schema 升级为 `1.3`；历史报告读取保持兼容并标记为 `legacy_unknown` 完整性。

## 2. 报告身份与持久化

- 新报告 ID 使用至少 128 位随机量，格式为 `rpt-` 加完整 UUIDv4 十六进制。
- 新报告只能 insert，不允许 ID 冲突时覆盖已有报告。
- 报告人工修改继续使用既有 revision CAS 更新路径。

## 3. 不可变规则执行身份

每次 review 开始时必须一次性捕获不可变规则执行快照，至少包含：

- 编译后的规则集合；
- rule version 与共享 revision；
- artifact manifest SHA-256、签名状态和 key ID。

规则命中与 `ReviewReport` 中的规则身份必须来自同一快照。规则晋级、回滚或同步不得改变
已经开始的审查。不得通过在整个 LLM 阶段持有规则引擎全局锁实现一致性。

## 4. 流水线完整性

新报告必须包含机器可判定字段：

- `pipeline_status`: `complete | degraded | failed | legacy_unknown`；
- `degraded_steps`：稳定 step 名集合；
- `error_codes`：稳定错误码集合；
- `rule_engine_executed`：确定性规则护栏是否成功执行。

规则引擎、LLM 或 merge 降级不能伪装成完整成功。空解析结果返回 `failed` 报告。TraceStep
增加 `status` 和 `error_code`，但保留自然语言 detail 与 duration。

## 5. 发现聚合与证据

- 同一条款、相同 `finding_type` 不能单独构成聚合依据。
- 同源 rule-rule 或 LLM-LLM 默认保留为独立发现。
- 跨来源发现只有在稳定风险主题相同或存在明确关联时才聚合。
- 聚合后的可见严重度不得低于任一被聚合发现的最高严重度。
- LLM quote 必须是对应条款原文子串或仅空白规范化后的子串；不合法 quote 不得作为证据持久化，
  并必须计入 LLM 降级统计。

## 6. 外部 LLM 与缓存边界

- 开发环境保持现有兼容：有 API key 时默认允许原文外发。
- 生产环境默认拒绝外部 LLM；只有租户策略显式设置 `allow_raw` 才允许。
- 策略只支持 `allow_raw` 或 `deny`；不把不完整的脱敏文本冒充原合同语义审查。
- LLM 缓存必须有容量上限并采用 LRU；key 继续绑定模型、prompt、角色和条款内容。

## 7. TDD 验收

- 报告 ID 含完整 32 位 UUID hex；重复新报告写入被拒绝且旧报告不变。
- 并发规则切换时，finding、version、revision 和 artifact identity 保持同一快照。
- 规则失败、LLM 部分失败、非法 quote、merge 失败均产生稳定完整性状态。
- 同一条款中“付款周期”和“无限责任”等独立问题不得互相吞并。
- 相关发现聚合后取最高严重度。
- 生产租户未授权时不初始化外部客户端；授权租户可使用，缓存不超过配置上限。

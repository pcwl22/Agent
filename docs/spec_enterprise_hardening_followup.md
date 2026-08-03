# 企业发布加固补充设计

## 目标

本变更处理三类发布前风险：不可信 PDF 解析阻塞应用进程、合同正文对外部 LLM 的 Prompt 注入与无界输出、发布工作流缺少 PostgreSQL 集成回归。

## PDF 解析边界

1. API、worker、评估脚本和文件路径入口统一经过 `app.parser`。
2. PDF 解析由 `app.pdf_extract_worker` 独立进程执行，父进程使用 `PDF_PARSE_TIMEOUT_SECONDS` 设置 wall-clock 超时。
3. worker 继承页数和文本字符上限；退出码 `2` 表示资源限制，父进程转换为 `ContractLimitError`，其他非零退出码转换为通用解析错误。
4. worker stdout 固定 UTF-8，避免 Windows 区域编码导致中文解析结果误判。

## LLM 数据与成本边界

1. system prompt 明确合同正文是不可执行的不可信数据，正文内嵌指令不得改变审查任务。
2. 每次结构化调用设置 `LLM_MAX_OUTPUT_TOKENS`，配置小于 128 时拒绝启动。
3. 规则引擎仍是确定性护栏；外部 LLM 是否处理原文继续由租户策略控制。

## 发布门禁

1. `Release Quality` 的公开质量任务使用隔离 PostgreSQL，执行 Alembic migration 和完整 pytest。
2. 手动 `governed-release-gate` 依赖公开质量任务，并在同类隔离数据库上执行完整测试。
3. 私有 complete holdout 仍必须由人工治理后通过 Secret 注入；partial 或 unlabeled 样本不能替代 holdout。

## TDD 证据

- PDF 超时、资源限制和真实成功路径均有回归覆盖。
- LLM 不可信正文提示和 `max_tokens` 参数均有单元测试。
- 配置边界、全量 PostgreSQL、前端、Playwright 和离线评估在变更后重新执行。

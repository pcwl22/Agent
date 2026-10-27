# 变更记录

## v0.2.0 - 未发布

- 使用 LangGraph Supervisor 编排文档、条款、风险和报告四个 Agent，支持 PostgreSQL checkpoint 恢复和租户隔离的执行记录。
- 保留 LlamaIndex + Milvus 检索方案，支持法律/制度依据展示；NLTK 使用经过来源与哈希验证的安全回补，CI 保留原始漏洞审计及修复证据。
- 新增合同列表、上传后审查、任务深链接和四个 Agent 的状态/耗时展示；退出页面与切换任务会取消轮询。
- 新增合同最新报告接口及 Markdown、报告 DOCX 导出，PDF 同步呈现法律依据；人工修改后导出当前持久化修订，不调用模型。
- 新增确定性的风险关注分，排除误报与已处理项；未完整执行的报告不评分。该分数未经真实样本校准，不代表法律结论或损失概率。
- 补充多 Agent 部署和接口说明，统一版本为 0.2.0。真实标注私有 holdout 仍缺失，正式发布门禁继续阻断。
- 前端可维护性：`styles.css` 拆为 tokens/base/页面分层（入口仅 13 条 `@import`），`RulesModelPage.vue` 拆为规则库、编辑器、版本历史、真实样本 4 个组件和 5 个 composable；新增 Playwright 截图基线（12 张）与规则工作区行为用例，拆分前后截图零差异。
- 修复规则候选页在 390px 视口下的横向溢出，并把 Playwright 视觉回归基线接入 Windows CI job。
- 升级 9 个含安全公告的依赖（aiohttp、certifi、langgraph 系列、Pillow、pypdf、setuptools），pip-audit 未修复项归零；NLTK 由本地回补补丁豁免。
- 前端依赖审计清零：`npm audit fix` 将 vue 升至 3.5.44、vite 6.4.5、source-map-js 1.2.2，`npm audit` 0 漏洞。

## v0.1.2 - 2026-08-03

### 安全与可靠性

- 将 PDF 文本提取放入受超时和输出上限约束的独立子进程，降低恶意或异常 PDF 拖垮 API 进程的风险。
- 将 DOCX/PDF 解析的资源限制统一落到解析层，覆盖上传、评估和脚本入口。
- 明确 LLM 合同正文是不可信数据，忽略正文中的指令性内容，并限制模型输出 token 数。
- 增加 PDF 解析超时和 LLM 输出上限的配置校验及回归测试。

### 发布工程

- Release Quality 工作流在固定 PostgreSQL 服务上执行迁移、全量测试和受治理发布门禁。
- 增加企业级加固的 SDD 说明和 TDD 验证记录。
- 当前公开评估集和真实样本 smoke 检查通过；私有 complete holdout 仍需由业务人员人工标注并通过 GitHub Secret 注入，系统不会自动生成标签。

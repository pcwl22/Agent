# 规格：Vue 前端替换 Streamlit

状态：已完成

目标：用 Vue 3 + Vite 替换 Streamlit 产品界面，保留现有审查能力，并提供更接近正式产品的交互体验。

## 1. 范围

### 做

- 健康状态：展示后端连接、LLM、鉴权、持久化类型。
- 配置栏：支持输入 API Base 和 API Key。API Base 保存到 `localStorage`，API Key 只保存到当前标签页的 `sessionStorage`。
- 上传审查：
  - 同步审查 `POST /review`。
  - 后台任务 `POST /review-jobs` + `GET /review-jobs/{job_id}`。
- 历史报告：进入归档时自动调用 `GET /reports`，点击加载 `GET /report/{id}`，支持刷新和两步确认删除。
- 报告详情：
  - 风险概览。
  - 原文条款高亮。
  - 风险发现筛选（风险等级、复核状态）。
  - 复核状态更新 `PATCH /report/{id}/finding/{finding_id}`。
  - PDF 下载 `GET /report/{id}/pdf`。
  - trace 展示。
- 前端可测逻辑：
  - API client header 构造、请求路径。
  - finding 筛选与排序。
  - PDF 文件名净化。
  - 菜单导航策略与迟到异步错误隔离。
  - 真实样本规则搜索。
- 真实样本验证：两组规则选择器默认折叠，显示已选数量，共享搜索框输入时自动展开并过滤规则。
- 全局错误：切换菜单时清除；旧导航作用域内迟到的异步失败不得污染新页面。

### 不做

- 登录页和多用户 UI。
- 前端路由拆页。
- UI 组件库。

## 2. 验收标准

| # | 验收点 |
|---|--------|
| V1 | `npm run test` 通过前端逻辑测试 |
| V2 | `npm run build` 通过 TypeScript + Vite 构建 |
| V3 | Vue 界面可配置 API key 并透传 `X-API-Key` |
| V4 | 可同步上传合同并展示报告 |
| V5 | 可提交后台任务并轮询状态 |
| V6 | 可加载历史报告 |
| V7 | 可筛选风险发现并更新复核状态 |
| V8 | 可下载 PDF |
| V9 | 从其他页面进入报告归档时自动读取最新列表，重复点击当前菜单不重复请求 |
| V10 | 页面切换后，旧页面迟到的异步失败不再显示为全局错误 |
| V11 | 真实样本规则选择默认折叠，搜索可按名称、标识、ID、依据和风险等级筛选 |

V9-V11 的详细行为与测试契约见 `docs/spec_frontend_navigation_and_real_sample_picker.md`。

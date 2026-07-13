# 规格：PDF 审查报告导出

状态：已完成
关联任务：PDF 报告导出

## 1. 目标与价值

把 `ReviewReport` 渲染成一份可交付的 PDF 审查报告，让法务/业务能直接下载、存档、转发。这是"产品感"的核心：产出物从 JSON 变成一份"拿得出手的文档"。

## 2. 范围

**做：**
- 一个独立模块 `app/report_pdf.py`，输入 `ReviewReport`，输出 PDF 字节流（`bytes`）。
- 一个 FastAPI 端点 `GET /report/{report_id}/pdf`，返回 `application/pdf` 附件下载。
- 中文正确渲染（合同与发现均为中文）。

**不做（本轮）：**
- 原文全文高亮排版（PDF 里只放摘要 + 发现清单 + trace，不重排整份合同）。
- Word/HTML 导出。
- 自定义模板/主题。

## 3. 技术选型

- **reportlab** —— 纯 Python，无系统依赖，可直接产出字节流。
- 中文字体用 reportlab 内置 CID 字体 **`STSong-Light`**（`UnicodeCIDFont`），无需外挂 ttf，跨平台稳定。字体注册失败时降级为 Helvetica 并记日志（英文报告仍可出，中文会乱码但不崩）。

## 4. 接口契约

```python
# app/report_pdf.py
def render_report_pdf(report: ReviewReport) -> bytes:
    """把审查报告渲染为 PDF 字节流。永不抛异常导致上层崩溃：
    字体不可用时降级英文字体；report 为空时输出一份'无内容'占位报告。"""
```

```
GET /report/{report_id}/pdf
  200 -> application/pdf, Content-Disposition: attachment; filename="<report_id>.pdf"
  404 -> 报告不存在

GET /report/{report_id}/pdf-data
  200 -> application/json，返回 filename、media_type、size、sha256 和 data_base64
  404 -> 报告不存在
```

`pdf-data` 是受同一 API Key 保护的自动化兼容回退。前端优先请求二进制 PDF；仅当浏览器
或扩展在网络层拦截二进制响应时，才请求 JSON/Base64 载荷并在浏览器内恢复 Blob。HTTP
4xx/5xx 业务错误、超时和用户取消不得被回退吞掉。

## 5. PDF 内容结构（从上到下）

1. **标题**：合同智能审查报告
2. **元信息表**：合同名、合同类型、报告号、生成时间
3. **风险概览**：高危 / 中危 / 低危 / 提示 / 合计（表格 + 颜色标记）
4. **发现清单**：按风险降序，每条一个块：
   - 序号 + 风险等级徽标（颜色）+ 标题
   - 类型、关联条款、复核状态
   - 问题说明（detail）
   - 修改建议（suggestion）
   - 依据来源（source_type / rule_id / reference / quote）
5. **执行轨迹 trace**（表格：步骤 / 详情 / 耗时）—— 可观测性，证明可信
6. **页脚**：页码 + "本报告由 AI 初审生成，需人工复核" 免责声明

## 6. 可靠性要求（企业级，非 demo）

- `render_report_pdf` 不因单条发现字段缺失而崩溃：字段用 `getattr`/默认值兜底。
- 空报告（0 条款 0 发现）也能生成合法 PDF。
- 字体注册全局只做一次（幂等）。
- 输出确定性：同一 report 多次渲染字节可不同（时间戳），但结构一致；测试断言 PDF 魔数与关键文本存在，不做字节级比对。

## 7. 验收标准（对应测试）

| # | 验收点 | 测试 |
|---|--------|------|
| A1 | 输出以 `%PDF` 开头且非空 | `test_render_returns_pdf_bytes` |
| A2 | 含中文标题/合同名（提取文本可见） | `test_pdf_contains_chinese_text` |
| A3 | 空报告不崩、仍是合法 PDF | `test_empty_report_renders` |
| A4 | 发现字段缺失（如 evidence.quote=None）不崩 | `test_finding_missing_optional_fields` |
| A5 | 风险概览数字与 summary 一致（文本可见） | `test_summary_counts_rendered` |
| A6 | 字体注册幂等，多次调用不报错 | `test_render_idempotent_font` |
| A7 | API 端点返回 200 + application/pdf | `test_api_pdf_endpoint_ok` |
| A8 | 不存在的 report_id → 404 | `test_api_pdf_endpoint_not_found` |
| A9 | JSON 回退可还原同一 PDF，并返回长度与 SHA-256 | `test_api_pdf_data_endpoint_ok` |
| A10 | 前端仅在二进制网络错误时使用 JSON 回退 | `api.test.ts` |

## 8. 验证方式

- 提取 PDF 文本：用 `pdfplumber`（已在依赖里）读回渲染出的 PDF，断言关键中文文本存在。这样验证"中文真的渲染进去了"，而不只是"没崩"。
- 浏览器自动化不能作为唯一判据。Codex Chrome 扩展可能对本地 PDF 导航或 Blob 下载返回 `ERR_BLOCKED_BY_CLIENT`；前端会在网络级 `TypeError` 时使用 `pdf-data` 回退。验证时应同时检查二进制接口 HTTP 200、`Content-Type: application/pdf`、回退载荷长度/SHA-256、PDF 魔数和非零长度，并在普通 Chrome 中完成人工下载复核。

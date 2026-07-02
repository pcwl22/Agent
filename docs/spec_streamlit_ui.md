# 规格：Streamlit 真实界面（增量升级）

状态：已完成
关联任务：Streamlit 真实界面

## 1. 目标

现有 `streamlit_app.py` 已具备：仪表盘、原文高亮、风险卡片、人工复核、trace。
本轮把它升级为"真实可交付的产品界面"，核心增量是打通刚做完的 **PDF 导出**，并补齐产品化细节。

## 2. 范围

**做：**
1. **PDF 下载按钮** —— 报告区顶部一键下载 PDF（调用后端 `GET /report/{id}/pdf`）。
2. **报告头部工具条** —— 合同名 / 报告号 / 下载按钮 同排，像真实产品的报告页。
3. **发现筛选** —— 按风险等级 / 复核状态过滤发现列表（法务实际使用时需要）。
4. **可测的纯逻辑抽取** —— 把与 Streamlit 渲染无关的逻辑抽成纯函数，便于 TDD：
   - `fetch_report_pdf(api_base, report_id) -> bytes | None`：拉取 PDF 字节，失败返回 None。
   - `filter_findings(findings, risk_levels, statuses) -> list`：按条件过滤并按风险降序排序。
   - `pdf_filename(report) -> str`：由合同名生成安全的下载文件名。

**不做（本轮）：**
- 换前端框架（仍用 Streamlit）。
- 多报告历史管理。
- 用户鉴权。

## 3. 接口契约（纯函数，可测）

```python
def fetch_report_pdf(api_base: str, report_id: str, timeout: int = 30) -> bytes | None:
    """GET {api_base}/report/{report_id}/pdf。
    200 且是 PDF -> 返回 bytes；任何异常/非200/非PDF -> None（不抛）。"""

def filter_findings(findings: list[dict],
                    risk_levels: set[str] | None = None,
                    statuses: set[str] | None = None) -> list[dict]:
    """按风险等级、复核状态过滤。None 表示不限。
    返回按风险严重度(high>medium>low>info)降序的新列表。"""

def pdf_filename(report: dict) -> str:
    """由 contract_name 生成下载文件名，去除非法字符，保证以 .pdf 结尾，非空。"""
```

## 4. 可靠性要求

- 后端未启动 / PDF 端点报错时，下载按钮不可用并给出提示，不让页面崩。
- `filter_findings` 输入空列表、未知等级、缺字段均不崩。
- `pdf_filename` 对含 `/ \ : * ? " < > |` 或空的合同名做净化，产出合法文件名。

## 5. 验收标准（对应测试 tests/test_streamlit_logic.py）

| # | 验收点 | 测试 |
|---|--------|------|
| B1 | 拉取 PDF 成功返回 bytes | `test_fetch_pdf_ok` |
| B2 | 非 200 / 网络异常 → None | `test_fetch_pdf_failure` |
| B3 | 返回非 PDF 内容 → None | `test_fetch_pdf_not_pdf` |
| B4 | 按风险等级过滤 | `test_filter_by_risk` |
| B5 | 按复核状态过滤 | `test_filter_by_status` |
| B6 | 过滤结果按风险降序 | `test_filter_sorted` |
| B7 | 空/缺字段不崩 | `test_filter_robust` |
| B8 | 文件名净化非法字符、保证 .pdf 结尾 | `test_pdf_filename_sanitize` |

## 6. 验证方式

- 纯函数用 pytest + `requests` 打桩（monkeypatch）覆盖 B1-B8。
- UI 集成：手动启动 `uvicorn` + `streamlit`，上传样本合同，点下载得到可打开的中文 PDF（人工验收）。

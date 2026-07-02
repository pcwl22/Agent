"""
Streamlit 前端纯逻辑 —— 与渲染解耦,便于单元测试。

对应 docs/spec_streamlit_ui.md。这里只放"可测的纯函数":
  - fetch_report_pdf : 从后端拉 PDF 字节(校验为真 PDF,可透传 API key)
  - filter_findings  : 按风险等级/复核状态过滤 + 风险降序排序
  - pdf_filename     : 由合同名生成安全的下载文件名

刻意不 import streamlit,使测试无需 Streamlit 运行时。
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

import requests

# 风险等级权重(与后端 RiskLevel.weight 对齐)
_RISK_WEIGHT = {"high": 3, "medium": 2, "low": 1, "info": 0}

# 文件名非法字符(Windows + POSIX 通用)
_ILLEGAL_FILENAME = re.compile(r'[/\\:*?"<>|\x00-\x1f]')


def auth_headers(api_key: str | None = None) -> dict[str, str]:
    """Build auth headers for API calls. Empty key means no auth header."""
    if not api_key:
        return {}
    return {"X-API-Key": api_key}


def fetch_report_pdf(
    api_base: str,
    report_id: str,
    timeout: int = 30,
    api_key: str | None = None,
) -> Optional[bytes]:
    """
    从后端拉取报告 PDF 字节。

    返回 None 的情况(不抛异常,交由前端提示):
      - 网络异常 / 后端未启动
      - HTTP 非 200
      - 返回内容不是合法 PDF(不以 %PDF 开头)
    """
    url = f"{api_base.rstrip('/')}/report/{report_id}/pdf"
    try:
        resp = requests.get(url, timeout=timeout, headers=auth_headers(api_key))
    except Exception:  # noqa: BLE001 —— 网络层任何异常都视为拉取失败
        return None
    if resp.status_code != 200:
        return None
    content = resp.content or b""
    if content[:4] != b"%PDF":
        return None
    return content


def fetch_reports(
    api_base: str,
    timeout: int = 10,
    api_key: str | None = None,
) -> list[dict]:
    """Fetch persisted report list. Fail closed to an empty list for UI safety."""
    try:
        resp = requests.get(
            f"{api_base.rstrip('/')}/reports",
            timeout=timeout,
            headers=auth_headers(api_key),
        )
    except Exception:  # noqa: BLE001
        return []
    if resp.status_code != 200:
        return []
    data = resp.json()
    return data if isinstance(data, list) else []


def create_review_job(
    api_base: str,
    filename: str,
    content: bytes,
    timeout: int = 30,
    api_key: str | None = None,
) -> dict | None:
    """Submit an async review job."""
    files = {"file": (filename, content)}
    try:
        resp = requests.post(
            f"{api_base.rstrip('/')}/review-jobs",
            files=files,
            timeout=timeout,
            headers=auth_headers(api_key),
        )
    except Exception:  # noqa: BLE001
        return None
    return resp.json() if resp.status_code == 200 else None


def fetch_review_job(
    api_base: str,
    job_id: str,
    timeout: int = 10,
    api_key: str | None = None,
) -> dict | None:
    """Fetch async review job status."""
    try:
        resp = requests.get(
            f"{api_base.rstrip('/')}/review-jobs/{job_id}",
            timeout=timeout,
            headers=auth_headers(api_key),
        )
    except Exception:  # noqa: BLE001
        return None
    return resp.json() if resp.status_code == 200 else None


def filter_findings(
    findings: list[dict],
    risk_levels: Optional[Iterable[str]] = None,
    statuses: Optional[Iterable[str]] = None,
) -> list[dict]:
    """
    过滤并排序审查发现。

    risk_levels : 仅保留这些风险等级(None = 全部)
    statuses    : 仅保留这些复核状态(None = 全部)
    返回:按风险严重度降序排列的列表。脏数据(缺字段/未知值)不崩,
          未知风险等级按权重 -1 排到最后。
    """
    risk_set = set(risk_levels) if risk_levels is not None else None
    status_set = set(statuses) if statuses is not None else None

    out = []
    for f in findings:
        if risk_set is not None and f.get("risk_level") not in risk_set:
            continue
        if status_set is not None and f.get("review_status", "pending") not in status_set:
            continue
        out.append(f)

    out.sort(key=lambda f: _RISK_WEIGHT.get(f.get("risk_level"), -1), reverse=True)
    return out


def pdf_filename(report: dict) -> str:
    """由合同名生成安全的下载文件名(.pdf)。空名兜底,非法字符净化。"""
    name = (report.get("contract_name") or "").strip()
    if not name:
        name = "contract_review"
    name = _ILLEGAL_FILENAME.sub("_", name)
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name

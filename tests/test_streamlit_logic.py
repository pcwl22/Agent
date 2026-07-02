"""
Streamlit 前端纯逻辑测试 (TDD)。

对应 docs/spec_streamlit_ui.md 的验收标准 B1-B8。

这些函数刻意与 Streamlit 渲染解耦,放在 app/ui_logic.py,
使其可脱离 Streamlit 运行时被单元测试覆盖。
"""
from __future__ import annotations

import pytest

from app.ui_logic import (
    auth_headers,
    create_review_job,
    fetch_report_pdf,
    fetch_reports,
    fetch_review_job,
    filter_findings,
    pdf_filename,
)


# --------------------------------------------------------------------------- #
# 打桩:模拟 requests.get 的响应
# --------------------------------------------------------------------------- #
class _FakeResp:
    def __init__(self, status_code=200, content=b"", raise_exc=None):
        self.status_code = status_code
        self.content = content
        self._raise = raise_exc

    def raise_for_status(self):
        if self._raise:
            raise self._raise


def _finding(fid, risk, status="pending"):
    return {
        "id": fid,
        "risk_level": risk,
        "review_status": status,
        "title": f"发现 {fid}",
        "finding_type": "risky_clause",
    }


# --------------------------------------------------------------------------- #
# B1: 拉取 PDF 成功
# --------------------------------------------------------------------------- #
def test_fetch_pdf_ok(monkeypatch):
    import app.ui_logic as m

    def fake_get(url, timeout=30, headers=None):
        assert url.endswith("/report/rpt-1/pdf")
        assert headers == {}
        return _FakeResp(200, b"%PDF-1.4 fake")

    monkeypatch.setattr(m.requests, "get", fake_get)
    data = fetch_report_pdf("http://x", "rpt-1")
    assert data == b"%PDF-1.4 fake"


# --------------------------------------------------------------------------- #
# B2: 非 200 / 网络异常 -> None
# --------------------------------------------------------------------------- #
def test_fetch_pdf_failure(monkeypatch):
    import app.ui_logic as m

    monkeypatch.setattr(m.requests, "get",
                        lambda url, timeout=30, headers=None: _FakeResp(500, b"err"))
    assert fetch_report_pdf("http://x", "rpt-1") is None

    def boom(url, timeout=30, headers=None):
        raise ConnectionError("refused")

    monkeypatch.setattr(m.requests, "get", boom)
    assert fetch_report_pdf("http://x", "rpt-1") is None


# --------------------------------------------------------------------------- #
# B3: 返回非 PDF 内容 -> None
# --------------------------------------------------------------------------- #
def test_fetch_pdf_not_pdf(monkeypatch):
    import app.ui_logic as m

    monkeypatch.setattr(m.requests, "get",
                        lambda url, timeout=30, headers=None: _FakeResp(200, b"<html>oops"))
    assert fetch_report_pdf("http://x", "rpt-1") is None


def test_fetch_pdf_sends_api_key(monkeypatch):
    import app.ui_logic as m

    def fake_get(url, timeout=30, headers=None):
        assert headers == {"X-API-Key": "secret"}
        return _FakeResp(200, b"%PDF-1.4 fake")

    monkeypatch.setattr(m.requests, "get", fake_get)
    assert fetch_report_pdf("http://x", "rpt-1", api_key="secret") == b"%PDF-1.4 fake"


def test_auth_headers():
    assert auth_headers("") == {}
    assert auth_headers(None) == {}
    assert auth_headers("secret") == {"X-API-Key": "secret"}


def test_fetch_reports(monkeypatch):
    import app.ui_logic as m

    class Resp(_FakeResp):
        def json(self):
            return [{"report_id": "rpt-1"}]

    monkeypatch.setattr(m.requests, "get", lambda url, timeout=10, headers=None: Resp(200, b""))
    assert fetch_reports("http://x") == [{"report_id": "rpt-1"}]


def test_fetch_review_job(monkeypatch):
    import app.ui_logic as m

    class Resp(_FakeResp):
        def json(self):
            return {"job_id": "job-1", "status": "succeeded"}

    monkeypatch.setattr(m.requests, "get", lambda url, timeout=10, headers=None: Resp(200, b""))
    assert fetch_review_job("http://x", "job-1")["status"] == "succeeded"


def test_create_review_job(monkeypatch):
    import app.ui_logic as m

    class Resp(_FakeResp):
        def json(self):
            return {"job_id": "job-1", "status": "queued"}

    def fake_post(url, files=None, timeout=30, headers=None):
        assert url.endswith("/review-jobs")
        return Resp(200, b"")

    monkeypatch.setattr(m.requests, "post", fake_post)
    assert create_review_job("http://x", "a.txt", b"hi")["job_id"] == "job-1"


# --------------------------------------------------------------------------- #
# B4: 按风险等级过滤
# --------------------------------------------------------------------------- #
def test_filter_by_risk():
    findings = [
        _finding("f1", "high"),
        _finding("f2", "medium"),
        _finding("f3", "low"),
    ]
    out = filter_findings(findings, risk_levels={"high", "medium"})
    ids = {f["id"] for f in out}
    assert ids == {"f1", "f2"}


# --------------------------------------------------------------------------- #
# B5: 按复核状态过滤
# --------------------------------------------------------------------------- #
def test_filter_by_status():
    findings = [
        _finding("f1", "high", "pending"),
        _finding("f2", "high", "confirmed"),
        _finding("f3", "high", "dismissed"),
    ]
    out = filter_findings(findings, statuses={"pending"})
    assert [f["id"] for f in out] == ["f1"]


# --------------------------------------------------------------------------- #
# B6: 过滤结果按风险降序
# --------------------------------------------------------------------------- #
def test_filter_sorted():
    findings = [
        _finding("f-low", "low"),
        _finding("f-high", "high"),
        _finding("f-info", "info"),
        _finding("f-med", "medium"),
    ]
    out = filter_findings(findings)
    assert [f["id"] for f in out] == ["f-high", "f-med", "f-low", "f-info"]


# --------------------------------------------------------------------------- #
# B7: 空/缺字段不崩
# --------------------------------------------------------------------------- #
def test_filter_robust():
    assert filter_findings([]) == []
    # 缺 risk_level / review_status 的脏数据不应导致崩溃
    dirty = [{"id": "x"}, {"id": "y", "risk_level": "unknown"}]
    out = filter_findings(dirty)
    assert isinstance(out, list)
    assert len(out) == 2


# --------------------------------------------------------------------------- #
# B8: 文件名净化
# --------------------------------------------------------------------------- #
def test_pdf_filename_sanitize():
    assert pdf_filename({"contract_name": "设备采购合同"}) == "设备采购合同.pdf"
    # 非法字符被净化
    name = pdf_filename({"contract_name": 'a/b\\c:d*e?f"g<h>i|j'})
    assert "/" not in name and "\\" not in name and ":" not in name
    assert name.endswith(".pdf")
    # 空名兜底
    assert pdf_filename({"contract_name": ""}).endswith(".pdf")
    assert pdf_filename({}).endswith(".pdf")
    # 已带 .pdf 不重复加
    assert pdf_filename({"contract_name": "x.pdf"}) == "x.pdf"

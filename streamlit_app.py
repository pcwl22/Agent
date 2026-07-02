"""
Streamlit 前端 —— 合同智能审查 Agent 的产品门面。

产品感三要素:
  1. 顶部风险仪表盘:高/中/低危一眼可见,建立"体检报告"心智
  2. 左侧原文高亮 + 右侧风险卡片:文档-批注式布局,非技术人也看得懂
  3. 每条发现附依据 + 人工复核按钮:可信、可审计、可交互

运行:
  streamlit run streamlit_app.py
依赖后端:
  uvicorn app.api:app --reload   (默认 http://127.0.0.1:8000)
"""
from __future__ import annotations

import html
import os

import requests
import streamlit as st

from app.ui_logic import (
    auth_headers,
    create_review_job,
    fetch_report_pdf,
    fetch_reports,
    fetch_review_job,
    filter_findings,
    pdf_filename,
)

API_BASE = os.getenv("API_BASE", "http://127.0.0.1:8000")
APP_API_KEY = os.getenv("APP_API_KEY", "")

# --------------------------------------------------------------------------- #
# 风险等级 -> 展示样式
# --------------------------------------------------------------------------- #
RISK_META = {
    "high": {"label": "高危", "color": "#e03131", "bg": "#ffe3e3", "emoji": "🔴"},
    "medium": {"label": "中危", "color": "#f08c00", "bg": "#fff3bf", "emoji": "🟡"},
    "low": {"label": "低危", "color": "#2f9e44", "bg": "#d3f9d8", "emoji": "🟢"},
    "info": {"label": "提示", "color": "#1971c2", "bg": "#d0ebff", "emoji": "🔵"},
}

STATUS_LABEL = {
    "pending": "待复核",
    "confirmed": "已确认",
    "dismissed": "已忽略",
    "resolved": "已处理",
}

FINDING_TYPE_LABEL = {
    "risky_clause": "风险条款",
    "missing_clause": "缺失条款",
    "ambiguous": "表述模糊",
    "unfavorable": "对我方不利",
    "compliance": "合规问题",
}

SOURCE_LABEL = {"rule": "规则库", "llm": "AI 判断", "hybrid": "规则+AI"}


# --------------------------------------------------------------------------- #
# 页面配置
# --------------------------------------------------------------------------- #
st.set_page_config(
    page_title="合同智能审查 Agent",
    page_icon="📑",
    layout="wide",
)


def _api_health() -> dict | None:
    try:
        r = requests.get(f"{API_BASE}/health", timeout=5)
        r.raise_for_status()
        return r.json()
    except Exception:
        return None


def _do_review(file) -> dict | None:
    files = {"file": (file.name, file.getvalue())}
    try:
        r = requests.post(
            f"{API_BASE}/review",
            files=files,
            headers=auth_headers(APP_API_KEY),
            timeout=180,
        )
        if r.status_code != 200:
            st.error(f"审查失败 ({r.status_code}): {r.text}")
            return None
        return r.json()
    except Exception as e:  # noqa: BLE001
        st.error(f"请求后端失败:{e}\n请确认已启动 API:uvicorn app.api:app")
        return None


def _update_status(report_id: str, finding_id: str, status: str) -> dict | None:
    try:
        r = requests.patch(
            f"{API_BASE}/report/{report_id}/finding/{finding_id}",
            json={"status": status},
            headers=auth_headers(APP_API_KEY),
            timeout=10,
        )
        if r.status_code == 200:
            return r.json()
        st.warning(f"更新失败:{r.text}")
    except Exception as e:  # noqa: BLE001
        st.warning(f"更新失败:{e}")
    return None


# --------------------------------------------------------------------------- #
# 渲染:风险仪表盘
# --------------------------------------------------------------------------- #
def render_dashboard(report: dict) -> None:
    s = report["summary"]
    cols = st.columns(5)
    cols[0].metric("发现总数", s["total"])
    cols[1].metric("🔴 高危", s["high"])
    cols[2].metric("🟡 中危", s["medium"])
    cols[3].metric("🟢 低危", s["low"])
    cols[4].metric("🔵 提示", s["info"])

    # 一句话体检结论
    if s["high"] > 0:
        st.error(f"发现 {s['high']} 项高危问题,建议法务重点复核后再签署。")
    elif s["medium"] > 0:
        st.warning(f"发现 {s['medium']} 项中危问题,建议修改后签署。")
    elif s["total"] > 0:
        st.info("仅有低危/提示项,整体风险可控。")
    else:
        st.success("未发现明显风险项。")

    # PDF 报告导出 —— 交付物
    render_pdf_download(report)


def render_pdf_download(report: dict) -> None:
    """拉取后端渲染的 PDF,提供一键下载。拉取失败时给出可读提示。"""
    report_id = report.get("report_id")
    if not report_id:
        return
    pdf_bytes = fetch_report_pdf(API_BASE, report_id, api_key=APP_API_KEY)
    if pdf_bytes:
        st.download_button(
            "📄 导出 PDF 审查报告",
            data=pdf_bytes,
            file_name=pdf_filename(report),
            mime="application/pdf",
            type="secondary",
        )
    else:
        st.caption("⚠️ PDF 暂不可用(后端未连接或渲染失败)。")


# --------------------------------------------------------------------------- #
# 渲染:原文高亮
# --------------------------------------------------------------------------- #
def render_highlighted_text(report: dict) -> None:
    """按 finding 关联条款,给原文条款着色。"""
    full_text = report["full_text"]
    clauses = {c["id"]: c for c in report["clauses"]}

    # 条款 -> 最高风险等级
    clause_risk: dict[str, str] = {}
    for f in report["findings"]:
        cid = f.get("clause_id")
        if not cid or cid not in clauses:
            continue
        cur = clause_risk.get(cid)
        if cur is None or RISK_WEIGHT[f["risk_level"]] > RISK_WEIGHT[cur]:
            clause_risk[cid] = f["risk_level"]

    # 按 char_start 排序,拼接高亮段
    ordered = sorted(clauses.values(), key=lambda c: c["char_start"])
    pieces: list[str] = []
    cursor = 0
    for c in ordered:
        start, end = c["char_start"], c["char_end"]
        if start < cursor or start >= len(full_text):
            continue
        # 条款之间的普通文本
        if start > cursor:
            pieces.append(_plain(full_text[cursor:start]))
        seg = full_text[start:end]
        risk = clause_risk.get(c["id"])
        if risk:
            meta = RISK_META[risk]
            pieces.append(
                f'<span style="background:{meta["bg"]};'
                f'border-left:4px solid {meta["color"]};'
                f'padding:2px 6px;display:block;margin:4px 0;border-radius:3px;">'
                f'{_plain(seg)}</span>'
            )
        else:
            pieces.append(_plain(seg))
        cursor = end
    if cursor < len(full_text):
        pieces.append(_plain(full_text[cursor:]))

    body = "".join(pieces)
    st.markdown(
        f'<div style="max-height:640px;overflow-y:auto;padding:16px;'
        f'border:1px solid #dee2e6;border-radius:8px;line-height:1.9;'
        f'font-size:14px;white-space:pre-wrap;">{body}</div>',
        unsafe_allow_html=True,
    )


RISK_WEIGHT = {"high": 3, "medium": 2, "low": 1, "info": 0}


def _plain(text: str) -> str:
    return html.escape(text)


# --------------------------------------------------------------------------- #
# 渲染:风险卡片
# --------------------------------------------------------------------------- #
def render_finding_card(report_id: str, f: dict) -> None:
    meta = RISK_META[f["risk_level"]]
    ftype = FINDING_TYPE_LABEL.get(f["finding_type"], f["finding_type"])
    ev = f.get("evidence") or {}
    src = SOURCE_LABEL.get(ev.get("source_type", ""), ev.get("source_type", ""))

    with st.container(border=True):
        st.markdown(
            f'{meta["emoji"]} **{meta["label"]}** · {ftype} · '
            f'<span style="color:#868e96;">来源:{src}</span>',
            unsafe_allow_html=True,
        )
        st.markdown(f"**{f['title']}**")
        st.write(f["detail"])

        if f.get("suggestion"):
            st.markdown(f"💡 **建议:** {f['suggestion']}")

        if ev.get("quote"):
            st.markdown(
                f'<div style="background:#f1f3f5;padding:8px;border-radius:4px;'
                f'font-size:13px;color:#495057;">「{_plain(ev["quote"])}」</div>',
                unsafe_allow_html=True,
            )
        if ev.get("reference"):
            st.caption(f"📖 依据:{ev['reference']}")

        # 人工复核门
        status = f.get("review_status", "pending")
        c1, c2, c3, c4 = st.columns([1.4, 1, 1, 1])
        c1.markdown(f"复核状态:**{STATUS_LABEL.get(status, status)}**")
        if c2.button("确认", key=f"cf-{f['id']}"):
            _apply_status(report_id, f["id"], "confirmed")
        if c3.button("忽略", key=f"dm-{f['id']}"):
            _apply_status(report_id, f["id"], "dismissed")
        if c4.button("已处理", key=f"rs-{f['id']}"):
            _apply_status(report_id, f["id"], "resolved")


def _apply_status(report_id: str, finding_id: str, status: str) -> None:
    updated = _update_status(report_id, finding_id, status)
    if updated:
        st.session_state.report = updated
        st.rerun()


# --------------------------------------------------------------------------- #
# 主界面
# --------------------------------------------------------------------------- #
def main() -> None:
    st.title("📑 合同智能审查 Agent")
    st.caption("上传商务合同,自动识别风险条款与缺失必备条款,输出带依据的审查报告。")

    health = _api_health()
    with st.sidebar:
        st.subheader("状态")
        if health:
            st.success("后端已连接")
            if health.get("llm_enabled"):
                st.info("AI 审查:已启用")
            else:
                st.warning("AI 审查:未配置 API key\n(仅规则引擎生效)")
        else:
            st.error("后端未连接\n请启动:uvicorn app.api:app")
        st.divider()
        st.caption(f"API: {API_BASE}")
        if APP_API_KEY:
            st.caption("权限:已配置 API key")
        st.divider()
        st.subheader("历史报告")
        reports = fetch_reports(API_BASE, api_key=APP_API_KEY)
        if reports:
            for item in reports[:10]:
                if st.button(
                    f"{item['contract_name']} · {item['total_findings']}项",
                    key=f"hist-{item['report_id']}",
                ):
                    r = requests.get(
                        f"{API_BASE}/report/{item['report_id']}",
                        headers=auth_headers(APP_API_KEY),
                        timeout=10,
                    )
                    if r.status_code == 200:
                        st.session_state.report = r.json()
                        st.rerun()
        else:
            st.caption("暂无历史报告")

    uploaded = st.file_uploader(
        "上传合同文件", type=["pdf", "docx", "doc", "txt"], accept_multiple_files=False
    )

    c_sync, c_async = st.columns(2)
    if uploaded and c_sync.button("开始审查", type="primary"):
        with st.spinner("审查中:解析 → 规则引擎 → AI 逐条审查 → 汇总…"):
            report = _do_review(uploaded)
        if report:
            st.session_state.report = report

    if uploaded and c_async.button("提交后台审查"):
        job = create_review_job(
            API_BASE, uploaded.name, uploaded.getvalue(), api_key=APP_API_KEY
        )
        if job:
            st.session_state.review_job_id = job["job_id"]
            st.success(f"任务已提交:{job['job_id']}")
        else:
            st.error("任务提交失败")

    job_id = st.session_state.get("review_job_id")
    if job_id:
        job = fetch_review_job(API_BASE, job_id, api_key=APP_API_KEY)
        if job:
            st.info(f"后台任务 {job_id}: {job['status']}")
            if job.get("status") == "succeeded" and job.get("report_id"):
                st.success(f"报告已生成:{job['report_id']}")
            if st.button("刷新任务状态"):
                st.rerun()

    report = st.session_state.get("report")
    if not report:
        st.info("上传一份合同并点击「开始审查」,即可查看审查报告。")
        return

    st.divider()
    render_dashboard(report)
    st.divider()

    left, right = st.columns([1.1, 1])
    with left:
        st.subheader("合同原文")
        st.caption("🔴 高危 🟡 中危 🟢 低危 —— 条款按最高风险着色")
        render_highlighted_text(report)
    with right:
        all_findings = report["findings"]
        st.subheader(f"审查发现 ({len(all_findings)})")

        # 筛选器:按风险等级 / 复核状态过滤
        fc1, fc2 = st.columns(2)
        risk_pick = fc1.multiselect(
            "风险等级",
            options=["high", "medium", "low", "info"],
            default=["high", "medium", "low", "info"],
            format_func=lambda r: RISK_META[r]["label"],
        )
        status_pick = fc2.multiselect(
            "复核状态",
            options=["pending", "confirmed", "dismissed", "resolved"],
            default=["pending", "confirmed", "dismissed", "resolved"],
            format_func=lambda s: STATUS_LABEL.get(s, s),
        )

        findings = filter_findings(
            all_findings,
            risk_levels=set(risk_pick),
            statuses=set(status_pick),
        )

        if not all_findings:
            st.success("未发现风险项。")
        elif not findings:
            st.info("当前筛选条件下没有发现项。")
        else:
            st.caption(f"显示 {len(findings)} / {len(all_findings)} 项")
        for f in findings:
            render_finding_card(report["report_id"], f)

    # 全链路 trace —— 可观测性
    with st.expander("🔍 执行轨迹 (trace)"):
        for step in report.get("trace", []):
            dur = step.get("duration_ms")
            dur_s = f" · {dur:.0f}ms" if dur else ""
            st.markdown(f"**{step['step']}**{dur_s}")
            st.caption(step["detail"])


if __name__ == "__main__":
    main()

"""Local read-only batch monitor. Never reads gold, prompts, keys, or starts inference."""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ARMS = ("initial", "self", "reviewer")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def database_progress(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    db.execute("BEGIN")
    try:
        states = {
            r["name"]: r["abort"] for r in db.execute("SELECT name,abort FROM arms")
        }
        case_statuses = {arm: Counter() for arm in ARMS}
        # Extract status within SQLite; no contract text, prediction labels or transcripts returned.
        for row in db.execute(
            "SELECT arm,json_extract(event,'$.decision.status') AS status FROM cases"
        ):
            case_statuses[row["arm"]][row["status"]] += 1
        result = {}
        for arm in ARMS:
            rows = list(
                db.execute("SELECT state,receipt FROM requests WHERE arm=?", (arm,))
            )
            usages, errors = [], Counter()
            for row in rows:
                if row["state"] != "done":
                    continue
                receipt = json.loads(row["receipt"])
                if receipt["kind"] == "error":
                    errors[receipt["code"]] += 1
                else:
                    usage = receipt["completion"].get("usage")
                    if isinstance(usage, dict) and all(
                        type(usage.get(k)) is int and usage[k] >= 0
                        for k in ("prompt_tokens", "completion_tokens")
                    ):
                        usages.append(usage)
            received = sum(r["state"] == "done" for r in rows)
            result[arm] = {
                "started": arm in states,
                "abort": states.get(arm) or None,
                "case_statuses": dict(case_statuses[arm]),
                "saved_cases": sum(case_statuses[arm].values()),
                "received_requests": received,
                "inflight_requests": sum(r["state"] == "sent" for r in rows),
                "reserved_unsent": sum(r["state"] == "reserved" for r in rows),
                "known_usage_requests": len(usages),
                "unknown_usage_requests": received - len(usages),
                "known_input_tokens": sum(u["prompt_tokens"] for u in usages),
                "known_output_tokens": sum(u["completion_tokens"] for u in usages),
                "provider_errors": dict(errors),
            }
        return result
    finally:
        db.close()


def progress(root):
    plan, batch = read(root / "plan.json"), read(root / "batch.json")
    if plan["schema_version"] != "durable-repeated-development/v1":
        raise ValueError("Unsupported batch schema")
    statuses = {r["repeat"]: r["status"] for r in batch["runs"]}
    repeats = []
    for name in plan["order"]:
        if not name.startswith("repeat-") or not name[7:].isdigit():
            raise ValueError("Invalid repeat name")
        db = root / name / "journal.sqlite3"
        repeats.append(
            {
                "name": name,
                "status": statuses.get(
                    name, "active" if batch["active_repeat"] == name else "pending"
                ),
                "arms": database_progress(db) if db.exists() else {},
            }
        )
    arms = [a for r in repeats for a in r["arms"].values()]
    report_path = root / "report/report.json"
    return {
        "schema_version": "durable-progress/v1",
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "status": batch["status"],
        "active_repeat": batch["active_repeat"],
        "unique_cases": len(plan["case_ids"]),
        "documents": plan["document_ids"],
        "model_alias": plan["provider"].get("requested_model", "离线模拟"),
        "planned_repeats": len(plan["order"]),
        "repeats": repeats,
        "received_requests": sum(a["received_requests"] for a in arms),
        "inflight_requests": sum(a["inflight_requests"] for a in arms),
        "unknown_usage_requests": sum(a["unknown_usage_requests"] for a in arms),
        "report_ready": batch["status"] in {"finished", "stopped"}
        and report_path.exists(),
        "note": "Per-database transactional snapshots; batch metadata and separate repeats may update between reads. Inflight is normal during collection and is not itself an unknown-usage receipt. No quality scoring here.",
    }


HTML = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>合同命题核验 · 采集进度</title>
<style>
:root{font-family:system-ui,'Microsoft YaHei',sans-serif;color:#1d2f32;background:#f1f5f4}
*{box-sizing:border-box}body{margin:0}main{max-width:1160px;margin:40px auto;padding:0 24px}
.eyebrow{color:#39766d;font-size:13px;letter-spacing:1px}h1{font-size:30px;margin:10px 0}
.sub{color:#5c6f73;line-height:1.7}.top{display:flex;justify-content:space-between;gap:20px;align-items:center}
button{border:1px solid #baccca;background:white;color:#245e56;padding:10px 20px;border-radius:9px;cursor:pointer}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:24px 0}
.stat,.round{border:1px solid #d6e2df;background:#fff;border-radius:14px;padding:20px}
.stat b{display:block;font-size:28px;margin:8px 0}.stat span,.hint{font-size:13px;color:#617779}
.round{margin-bottom:18px}.round-head{display:flex;justify-content:space-between;align-items:center;margin-bottom:16px}
h2{font-size:18px;margin:0}.badge{border-radius:20px;padding:5px 12px;background:#edf4f2;font-size:13px;color:#356c61}
.branches{display:grid;grid-template-columns:repeat(3,1fr);gap:22px}.branch h3{font-size:15px;margin:0 0 12px}
progress{width:100%;height:12px;accent-color:#338373}.count{display:flex;justify-content:space-between;font-size:13px;margin:8px 0 12px}
.details{font-size:13px;color:#556c70;line-height:1.8}.bad{color:#a64b38}.error{color:#a64b38;min-height:22px}
footer{font-size:13px;color:#627477;line-height:1.8;margin:24px 0}
@media(max-width:760px){main{margin:24px auto;padding:0 16px}.stats{grid-template-columns:repeat(2,1fr)}.branches{grid-template-columns:1fr}.top{align-items:flex-start}h1{font-size:24px}}
</style><main>
<div class="top"><div><div class="eyebrow">CONTRACT VERIFICATION</div><h1>配对评测采集进度</h1><div class="sub" id="subtitle">正在读取本地账本…</div></div><button id="refresh">刷新</button></div>
<div class="stats"><div class="stat">批次状态<b id="state">—</b><span id="current">—</span></div><div class="stat">已返回请求<b id="requests">—</b><span>包括成功响应与错误收据</span></div><div class="stat">在途请求<b id="inflight">—</b><span>尚未保存响应</span></div><div class="stat">消耗未知<b id="unknown">—</b><span>已返回但未取得 token 使用量</span></div></div>
<div class="error" id="error" role="status"></div><div id="rounds"></div>
<footer><div id="time">—</div><div id="report">—</div>每 10 秒刷新。成功判断、失败和待复核均计入已保存终态；终态齐全不代表答案正确。各轮使用相同案例，重复次数不会增加独立样本数。</footer>
</main><script>
const labels={initial:'初稿',self:'同预算自查',reviewer:'独立审查'};
const states={running:'采集中',finished:'采集结束',stopped:'已停止',blocked:'需对账',interrupted:'已中断',active:'进行中',pending:'待执行'};
const node=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e};
const put=(id,text)=>document.getElementById(id).textContent=text;
async function refresh(){
 const button=document.getElementById('refresh');button.disabled=true;
 try{
  const res=await fetch('/api/progress',{cache:'no-store'});if(!res.ok)throw Error('暂时无法读取账本，请稍后刷新');const p=await res.json();
  put('state',states[p.status]||p.status);put('current',p.active_repeat?'当前 '+p.active_repeat:'采集进程无活动轮次');
  put('subtitle',`${p.documents.length} 份合同 · ${p.unique_cases} 个不同命题 · ${p.planned_repeats} 轮配对 · ${p.model_alias}`);
  put('requests',p.received_requests);put('inflight',p.inflight_requests);put('unknown',p.unknown_usage_requests);put('error','');
  const rounds=document.getElementById('rounds');rounds.replaceChildren();
  for(const r of p.repeats){
   const card=node('section',undefined,'round'),head=node('div',undefined,'round-head');head.append(node('h2',r.name),node('span',states[r.status]||r.status,'badge'));card.append(head);
   const branches=node('div',undefined,'branches');
   for(const [arm,label] of Object.entries(labels)){
    const a=r.arms[arm],branch=node('div',undefined,'branch');branch.append(node('h3',label));
    const bar=node('progress');bar.max=p.unique_cases;bar.value=a?a.saved_cases:0;bar.setAttribute('aria-label',label+' 已保存案例');branch.append(bar);
    const count=node('div',undefined,'count');count.append(node('span','已保存终态'),node('strong',`${a?a.saved_cases:0} / ${p.unique_cases}`));branch.append(count);
    if(a){const s=a.case_statuses;branch.append(node('div',`成功判断 ${s.completed||0} · 待复核 ${s.needs_review||0} · 失败 ${s.failed||0}`,'details'));
     branch.append(node('div',`返回 ${a.received_requests} · 在途 ${a.inflight_requests} · 消耗未知 ${a.unknown_usage_requests}`,'details'));
     branch.append(node('div',`已知输入 ${a.known_input_tokens.toLocaleString()} / 输出 ${a.known_output_tokens.toLocaleString()} token`,'details'));
     const errors=Object.entries(a.provider_errors).map(([k,v])=>`${k} × ${v}`).join('；');if(errors)branch.append(node('div',errors,'details bad'));
     if(a.abort)branch.append(node('div','停止原因：'+a.abort,'details bad'));
    }else branch.append(node('div','尚未启动','details'));branches.append(branch);
   }card.append(branches);rounds.append(card);
  }
  put('time','最近快照：'+new Date(p.observed_at).toLocaleString());
  put('report',p.report_ready?'最终报告已生成，可查看实验目录中的 report/report.md。':'最终评分将在整批结束并通过独立审计后生成。');
 }catch(e){put('error',e.message)}finally{button.disabled=false}
}
document.getElementById('refresh').addEventListener('click',refresh);refresh();setInterval(refresh,10000);
</script></html>"""


def handler(root):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            port = self.server.server_address[1]
            if self.headers.get("Host") not in {
                f"127.0.0.1:{port}",
                f"localhost:{port}",
            }:
                self.send_error(403)
                return
            route = urlsplit(self.path).path
            if route == "/":
                payload, kind = HTML.encode("utf-8"), "text/html; charset=utf-8"
            elif route == "/api/progress":
                try:
                    payload = json.dumps(progress(root), ensure_ascii=False).encode(
                        "utf-8"
                    )
                except (OSError, ValueError, sqlite3.Error):
                    self.send_error(503, "Progress snapshot temporarily unavailable")
                    return
                kind = "application/json; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8768)
    args = parser.parse_args()
    root = args.batch.resolve()
    progress(root)
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler(root)) as server:
        print(f"http://127.0.0.1:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()

"""ISP Compare -- local dashboard. Run: python app.py  (opens http://127.0.0.1:8088)"""
import csv
import io
import itertools
import json
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import db
import links
import paths
import netplat
import runner
import summary
from probes import http_probe, login_session
from probes import mtr as probes_mtr

HOST, PORT = "127.0.0.1", int(os.environ.get("ISP_COMPARE_PORT", 8088))
STATIC = Path(__file__).parent / "static"

app = FastAPI(title="ISP Compare")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class LinkIn(BaseModel):
    label: str
    src_ip: str | None = None
    iface: str | None = None
    dns: list[str] | None = None


class RunIn(BaseModel):
    name: str = ""
    notes: str = ""
    targets: list[str]
    links: list[LinkIn]
    settings: dict = {}


class LoginIn(BaseModel):
    name: str
    url: str


class TargetListIn(BaseModel):
    name: str
    targets: list[str]


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/interfaces")
def interfaces():
    return links.list_interfaces()


@app.get("/api/sessions")
def sessions():
    return {"sessions": login_session.list_sessions(), "login": login_session.status()}


@app.post("/api/sessions/login")
def session_login(body: LoginIn):
    try:
        login_session.start_login(body.name.strip(), http_probe.normalize_target(body.url))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return login_session.status()


@app.post("/api/sessions/login/done")
def session_login_done():
    login_session.finish()
    return login_session.status()


@app.delete("/api/sessions/{name}")
def session_delete(name: str):
    try:
        login_session.delete(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/api/defaults")
def defaults():
    d = dict(runner.DEFAULTS)
    if not netplat.capabilities()["page_load"]:
        d["checks"] = [c for c in d["checks"] if c != "page"]
    return d


@app.get("/api/platform")
def platform():
    return {**netplat.capabilities(), "packaged": paths.FROZEN, "data_dir": str(paths.data_dir())}


@app.post("/api/quit")
def quit_app():
    """Stop the app from the dashboard (the macOS .app has no window to close)."""
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return {"ok": True}


def _check_link_ips(link_list):
    """Reject links whose source IP is no longer on this machine (laptop moved to
    another network since the page loaded) -- every probe would fail with WinError 10049."""
    problems = netplat.check_links([l.src_ip for l in link_list])
    if problems:
        raise HTTPException(409, "; ".join(problems))
    current = {i["ip"] for i in links.list_interfaces()}
    stale = [f"{l.label} ({l.src_ip})" for l in link_list if l.src_ip and l.src_ip not in current]
    if stale:
        raise HTTPException(409, f"IP no longer on this laptop: {', '.join(stale)}. "
                                 f"Network changed - click Refresh interfaces and pick the link again.")


@app.post("/api/runs")
def create_run(body: RunIn):
    if not body.targets or not body.links:
        raise HTTPException(400, "need at least one target and one link")
    labels = [l.label for l in body.links]
    if len(set(labels)) != len(labels):
        raise HTTPException(400, "link labels must be unique")
    _check_link_ips(body.links)
    run_id = runner.start(body.name, body.notes, body.targets,
                          [l.model_dump() for l in body.links], body.settings)
    return {"id": run_id}


@app.get("/api/runs")
def list_runs():
    return db.list_runs()


@app.get("/api/runs/{run_id}")
def get_run(run_id: int):
    run = db.get_run(run_id)
    if not run:
        raise HTTPException(404)
    run["progress"] = runner.status(run_id)
    return run


@app.post("/api/runs/{run_id}/cancel")
def cancel_run(run_id: int):
    if run_id in runner.progress:
        runner.progress[run_id]["cancel"] = True
    return {"ok": True}


@app.delete("/api/runs/{run_id}")
def delete_run(run_id: int):
    db.delete_run(run_id)
    return {"ok": True}


@app.get("/api/compare")
def compare(series: list[str] = Query(...)):
    """series = ["<run_id>:<link label>", ...]; returns results grouped by target."""
    return summary.compare(series)


class AnalyzeIn(BaseModel):
    series: list[str]


def _run_claude(aid, series):
    """Headless Claude Code (`claude -p`) on the compact results; uses the local
    Claude Code login. No tools, no MCP, no saved session -- text in, text out."""
    claude = shutil.which("claude")
    if not claude:
        db.finish_analysis(aid, "error", "`claude` CLI not found in PATH.")
        return
    prompt = summary.ANALYSIS_PROMPT + json.dumps(summary.compact(series), separators=(",", ":"))
    # If the dashboard was started from a terminal inside a Claude Code session, the
    # session's variables leak in and make the child CLI pick the wrong auth/session.
    env = {k: v for k, v in os.environ.items()
           if not (k == "CLAUDECODE" or k.startswith(("CLAUDE_CODE_", "CLAUDE_AGENT_SDK")) or k == "CLAUDE_PID")}
    try:
        p = subprocess.run(
            [claude, "-p", "--tools", "", "--no-session-persistence", "--strict-mcp-config",
             "--output-format", "json"],
            input=prompt, capture_output=True, text=True, encoding="utf-8",
            timeout=300, cwd=db.DB_PATH.parent, env=env)
        try:
            out = json.loads(p.stdout)
        except ValueError:
            out = {}
        if p.returncode == 0 and out.get("result") and not out.get("is_error"):
            db.finish_analysis(aid, "done", out["result"].strip())
        else:
            # stderr carries harmless warnings (e.g. connectors disabled); prefer the real result text
            detail = out.get("result") or p.stdout.strip() or p.stderr.strip() or f"exit {p.returncode}"
            db.finish_analysis(aid, "error", detail[-2000:])
    except subprocess.TimeoutExpired:
        db.finish_analysis(aid, "error", "Claude did not answer within 5 minutes.")
    except Exception as e:
        db.finish_analysis(aid, "error", f"{type(e).__name__}: {e}")


@app.post("/api/analyze")
def analyze(body: AnalyzeIn):
    aid = db.create_analysis(body.series)
    threading.Thread(target=_run_claude, args=(aid, body.series), daemon=True).start()
    return {"id": aid}


@app.get("/api/analyze/{aid}")
def get_analysis(aid: int):
    a = db.get_analysis(aid)
    if not a:
        raise HTTPException(404)
    return a


@app.get("/api/analyses")
def list_analyses(series: list[str] = Query(...)):
    return db.analyses_for_series(series)


@app.get("/api/targets")
def targets():
    return db.all_targets()


@app.get("/api/trend")
def trend(target: str):
    rows = db.target_history(target)
    points = {}
    for r in rows:
        p = points.setdefault((r["run_id"], r["link_label"]), {
            "run_id": r["run_id"], "run_name": r["run_name"], "link": r["link_label"],
            "time": r["created_at"]})
        d = r["data"]
        if r["kind"] == "http":
            p.update(ttfb_ms=d.get("ttfb_ms"), total_ms=d.get("total_ms"), tcp_ms=d.get("tcp_ms"))
        else:
            p.update(ping_ms=d.get("avg_ms"), loss_pct=d.get("loss_pct"))
    return sorted(points.values(), key=lambda p: p["time"])


# ---- Live MTR: continuous mtr per link, polled by the UI, optionally saved as a run ----

live_mtr = {}  # session id -> {"targets", "entries": [one per target x link], "created_at"}
_mtr_ids = itertools.count(1)
MAX_LIVE_TARGETS = 20


class LiveMtrIn(BaseModel):
    targets: list[str]
    links: list[LinkIn]
    interval: float = 1.0
    max_minutes: int = 60


class SaveMtrIn(BaseModel):
    name: str = ""
    notes: str = ""


@app.post("/api/mtr")
def start_live_mtr(body: LiveMtrIn):
    if not body.links:
        raise HTTPException(400, "pick at least one link")
    _check_link_ips(body.links)
    targets = list(dict.fromkeys(http_probe.normalize_target(t) for t in body.targets if t.strip()))
    if not targets:
        raise HTTPException(400, "enter at least one target")
    if len(targets) > MAX_LIVE_TARGETS:
        raise HTTPException(400, f"max {MAX_LIVE_TARGETS} targets per live MTR")
    sess = {"targets": targets, "entries": [], "links": [], "created_at": db.now()}
    for l in body.links:
        iface = links.interface_for(l.src_ip) if l.src_ip else links.default_interface()
        sess["links"].append({"label": l.label, "src_ip": l.src_ip,
                              "iface": iface["alias"] if iface else l.iface, "info": {"interface": iface}})
        for target in targets:
            host = urlsplit(target).hostname
            entry = {"target": target, "host": host, "label": l.label, "src_ip": l.src_ip,
                     "iface": iface["alias"] if iface else l.iface, "dst": None, "error": None, "mtr": None}
            try:
                entry["dst"] = http_probe.resolve(host, l.src_ip, iface["dns"] if iface else None)[0]
                entry["mtr"] = probes_mtr.LiveMtr(entry["dst"], l.src_ip, max(0.2, body.interval),
                                                  max_seconds=max(1, body.max_minutes) * 60)
            except Exception as e:
                entry["error"] = f"{type(e).__name__}: {e}"
            sess["entries"].append(entry)
    sid = next(_mtr_ids)
    live_mtr[sid] = sess
    return {"id": sid}


def _mtr_session(sid):
    sess = live_mtr.get(sid)
    if not sess:
        raise HTTPException(404, "live MTR session not found (dashboard restarted?)")
    return sess


@app.get("/api/mtr/{sid}")
def get_live_mtr(sid: int):
    sess = _mtr_session(sid)
    return {"targets": sess["targets"], "entries": [
        {"target": e["target"], "host": e["host"], "label": e["label"], "iface": e["iface"],
         "src_ip": e["src_ip"], "dst": e["dst"], "error": e["error"],
         **(e["mtr"].snapshot() if e["mtr"] else {"running": False, "hops": []})}
        for e in sess["entries"]]}


@app.post("/api/mtr/{sid}/stop")
def stop_live_mtr(sid: int):
    for e in _mtr_session(sid)["entries"]:
        if e["mtr"]:
            e["mtr"].stop()
    return {"ok": True}


@app.post("/api/mtr/{sid}/save")
def save_live_mtr(sid: int, body: SaveMtrIn):
    """Stop and store as a normal run (check = mtr) so it shows in Runs/Compare/MCP."""
    sess = _mtr_session(sid)
    stop_live_mtr(sid)
    first = urlsplit(sess["targets"][0]).hostname
    name = body.name or f"Live MTR {first}" + (f" +{len(sess['targets']) - 1}" if len(sess["targets"]) > 1 else "")
    run_id = db.create_run(name, body.notes, {"checks": ["mtr"], "live_mtr": True}, sess["targets"])
    for l in sess["links"]:
        link = dict(l)
        link.update({k: v for k, v in links.public_info(l["src_ip"]).items() if k != "error"})
        db.save_link(run_id, link)
    for e in sess["entries"]:
        data = e["mtr"].snapshot(final=True) if e["mtr"] else {"error": e["error"]}
        db.save_result(run_id, e["label"], e["target"], "mtr", data)
    db.finish_run(run_id)
    return {"run_id": run_id}


@app.get("/api/target-lists")
def get_target_lists():
    return db.target_lists()


@app.post("/api/target-lists")
def save_target_list(body: TargetListIn):
    db.save_target_list(body.name, body.targets)
    return {"ok": True}


@app.get("/api/runs/{run_id}/export.csv")
def export_csv(run_id: int):
    run = db.get_run(run_id)
    if not run:
        raise HTTPException(404)
    rows = {}
    for r in db.results(run_id):
        row = rows.setdefault((r["link_label"], r["target"]), {
            "run_id": run_id, "run_name": run["name"], "link": r["link_label"], "target": r["target"]})
        d = r["data"]
        if r["kind"] == "page":
            for k in ("status", "ttfb_ms", "fcp_ms", "lcp_ms", "dcl_ms", "load_ms", "fully_loaded_ms",
                      "load_timeout", "login_page", "session", "final_url", "requests", "bytes", "domains", "failed_count", "error"):
                row[f"page_{k}"] = d.get(k)
            row["page_failed"] = "; ".join(f"{f['error']} {f['url']}" for f in d.get("failed") or [])
        elif r["kind"] == "http":
            for k in ("status", "dns_ms", "tcp_ms", "tls_ms", "ttfb_ms", "total_ms", "bytes",
                      "mbps", "remote_ip", "cert_issuer", "error"):
                row[f"http_{k}"] = d.get(k)
        elif r["kind"] in ("ping", "tcp"):
            for k in ("loss_pct", "min_ms", "avg_ms", "max_ms", "jitter_ms"):
                row[f"{r['kind']}_{k}"] = d.get(k)
        elif r["kind"] == "mtr":
            hops = d.get("hops", [])
            last = next((h for h in reversed(hops) if h.get("ip")), None)
            row["mtr_hops"] = len(hops)
            row["mtr_reached"] = d.get("reached")
            row["mtr_last_answering_ip"] = last and last["ip"]
            row["mtr_final_avg_ms"] = last and last.get("avg_ms")
            row["mtr_final_loss_pct"] = last and last.get("loss_pct")
            row["mtr_flags"] = "; ".join(f"hop {h['hop']} {f}" for h in hops for f in h.get("flags", []))
            row["mtr_path"] = " > ".join(h["ip"] or "*" for h in hops)
            row["mtr_error"] = d.get("error")
    for l in run["links"]:
        sp = (l.get("info") or {}).get("speed") or {}
        if not sp:
            continue
        cols = {"speed_download_mbps": sp.get("download_mbps"), "speed_upload_mbps": sp.get("upload_mbps"),
                "speed_idle_latency_ms": (sp.get("idle_latency") or {}).get("median_ms"),
                "speed_loaded_latency_down_ms": ((sp.get("download") or {}).get("loaded_latency") or {}).get("median_ms"),
                "speed_loaded_latency_up_ms": ((sp.get("upload") or {}).get("loaded_latency") or {}).get("median_ms"),
                "speed_colo": sp.get("colo"), "speed_error": sp.get("error")}
        for (label, _), row in rows.items():
            if label == l["label"]:
                row.update(cols)
    return _csv(list(rows.values()), f"isp-compare-run{run_id}.csv")


def _csv(rows, filename):
    fields = list(dict.fromkeys(k for r in rows for k in r))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields)
    w.writeheader()
    w.writerows(rows)
    # BOM so Excel/LibreOffice open UTF-8 (en dash in labels, →) correctly
    return PlainTextResponse("﻿" + buf.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/api/runs/{run_id}/export-mtr.csv")
def export_mtr_csv(run_id: int):
    """One row per hop per (link, target): the full MTR tables."""
    run = db.get_run(run_id)
    if not run:
        raise HTTPException(404)
    rows = []
    for r in db.results(run_id):
        if r["kind"] != "mtr":
            continue
        d = r["data"]
        base = {"run_id": run_id, "run_name": run["name"], "link": r["link_label"],
                "target": r["target"], "dst_ip": d.get("dst"), "cycles": d.get("cycles")}
        if not d.get("hops"):
            rows.append({**base, "error": d.get("error")})
        for h in d.get("hops", []):
            rows.append({**base, "hop": h["hop"], "ip": h.get("ip") or "???", "host": h.get("host"),
                         "asn": h.get("asn"), "loss_pct": h.get("loss_pct"), "snt": h.get("sent"),
                         "last_ms": h.get("last_ms"), "avg_ms": h.get("avg_ms"), "best_ms": h.get("min_ms"),
                         "wrst_ms": h.get("max_ms"), "stdev_ms": h.get("stdev_ms"),
                         "jitter_ms": h.get("jitter_ms"), "flags": "; ".join(h.get("flags", [])),
                         "other_ips": " ".join(h.get("other_ips", []))})
    rows.sort(key=lambda x: (x["link"], x["target"], x.get("hop") or 0))
    return _csv(rows, f"isp-compare-run{run_id}-mtr.csv")


@app.get("/api/runs/{run_id}/export.json")
def export_json(run_id: int):
    return {"run": db.get_run(run_id), "results": db.results(run_id)}


def _already_running():
    """A second double-click just opens the dashboard of the running copy."""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/api/platform", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def main():
    url = f"http://{HOST}:{PORT}"
    if sys.stdout is None:          # windowed .app: no console to print to
        sys.stdout = sys.stderr = open(paths.data_dir() / "isp-compare.log", "a", buffering=1)
    if _already_running():
        print(f"ISP Compare is already running - opening {url}")
        if not os.environ.get("ISP_COMPARE_NO_BROWSER"):
            webbrowser.open(url)
        return
    db.init()
    print(f"ISP Compare is running on {url}  ({netplat.PLATFORM})")
    print(f"Results are saved in {paths.data_dir()}")
    if paths.FROZEN:
        print("Keep this window open while testing. Close it (or click Quit in the dashboard) to stop.")
    if netplat.PLATFORM != "android" and not os.environ.get("ISP_COMPARE_NO_BROWSER"):
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning", log_config=None)


if __name__ == "__main__":
    main()

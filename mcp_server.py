"""Read-only MCP server exposing ISP Compare results to Claude Code.

Reads data/results.db directly, so the dashboard doesn't need to be running.
Register:  claude mcp add -s user isp-compare -- python <path>/mcp_server.py
"""
from mcp.server.fastmcp import FastMCP

import db
import summary

mcp = FastMCP("isp-compare", instructions=(
    "Read-only access to ISP Compare test results (app performance over several uplinks, "
    "e.g. office ISP vs phone tethering). Start with list_runs, then get_run for a whole run "
    "or compare_links to compare links across runs (series = '<run_id>:<link label>'). "
    "Use get_target_detail for one app's full hop-by-hop data."))


@mcp.tool()
def list_runs(limit: int = 20) -> list:
    """Most recent test runs: id, time, name, notes, status, target count, links (label, ISP, public IP)."""
    return summary.run_list(limit)


@mcp.tool()
def get_run(run_id: int) -> dict:
    """Compact results of one run, all its links side by side: link/interface/Wi-Fi/gateway info
    and per-target HTTP phases, ping, TCP ping, DNS resolvers and MTR hops."""
    s = summary.all_series(run_id)
    if not s:
        return {"error": f"run {run_id} not found"}
    return summary.compact(s)


@mcp.tool()
def compare_links(series: list[str]) -> dict:
    """Compare any links from any runs, e.g. ["3:Office", "5:Tether"] (format '<run_id>:<link label>')."""
    return summary.compact(series)


@mcp.tool()
def get_target_detail(run_id: int, target: str) -> dict:
    """Full (uncompacted) results for one target URL in a run, including raw HTTP samples and
    every MTR hop field. Target must match the stored URL (see get_run keys)."""
    c = summary.compare(summary.all_series(run_id))
    return {"links": [s["key"] for s in c["series"]], "results": c["targets"].get(target)
            or {"error": "target not in run", "targets": list(c["targets"])}}


@mcp.tool()
def get_trend(target: str) -> list:
    """History of one target across all runs: per run+link the HTTP total/TTFB/TCP and ping avg/loss."""
    points = {}
    for r in db.target_history(target):
        p = points.setdefault((r["run_id"], r["link_label"]), {
            "run": f"#{r['run_id']} {r['run_name']}", "link": r["link_label"], "time": r["created_at"]})
        d = r["data"]
        if r["kind"] == "http":
            p.update(total_ms=d.get("total_ms"), ttfb_ms=d.get("ttfb_ms"), tcp_ms=d.get("tcp_ms"))
        else:
            p.update(ping_ms=d.get("avg_ms"), loss_pct=d.get("loss_pct"))
    return sorted(points.values(), key=lambda p: p["time"])


@mcp.tool()
def list_targets() -> list:
    """Every target URL that has stored results."""
    return db.all_targets()


@mcp.tool()
def get_saved_analyses(run_id: int) -> list:
    """Analyses previously generated with the dashboard's 'Analyze with Claude' button for a run."""
    return db.analyses_for_run(run_id)


if __name__ == "__main__":
    db.init(mark_interrupted=False)  # the dashboard may be mid-run
    mcp.run()

"""Builds comparison data from stored results.

`compare()` is the full structure the dashboard renders; `compact()` trims it
(no raw samples, short hop rows) for Claude -- used by the MCP server and the
"Analyze with Claude" button.
"""
import db


def compare(series):
    """series = ["<run_id>:<link label>", ...] -> {"series": [...], "targets": {target: {key: {kind: data}}}}"""
    out = {"series": [], "targets": {}}
    for sk in series:
        run_id, label = sk.split(":", 1)
        run = db.get_run(int(run_id))
        if not run:
            continue
        link = next((l for l in run["links"] if l["label"] == label), {"label": label})
        out["series"].append({"key": sk, "run_id": run["id"], "run_name": run["name"],
                              "run_notes": run["notes"], "created_at": run["created_at"], **link})
        for r in db.results(int(run_id), label):
            out["targets"].setdefault(r["target"], {}).setdefault(sk, {})[r["kind"]] = r["data"]
    return out


def all_series(run_id):
    run = db.get_run(run_id)
    return [f"{run_id}:{l['label']}" for l in run["links"]] if run else []


def _pick(d, keys):
    return {k: d.get(k) for k in keys if d and d.get(k) not in (None, "", [])}


def _link(s):
    info = s.get("info") or {}
    iface = info.get("interface") or {}
    w = iface.get("wifi")
    wr = info.get("wifi_during_run")
    return {
        "key": s["key"], "run": f"#{s['run_id']} {s['run_name']}", "time": s["created_at"],
        "notes": s.get("run_notes"),
        "interface": _pick(iface, ("alias", "media", "ip", "mac", "link_speed", "gateway",
                                   "gateway_mac", "dns")),
        "public_ip": s.get("public_ip"), "isp": s.get("isp"),
        "gateway_ping": _pick(info.get("gateway_ping"), ("loss_pct", "avg_ms", "max_ms", "jitter_ms")),
        "wifi": _pick(w, ("ssid", "bssid", "band", "channel", "radio", "rssi_dbm", "signal_pct",
                          "rx_mbps", "tx_mbps")) if w else None,
        "wifi_during_run": _pick(wr, ("rssi_min", "rssi_avg", "rssi_max", "bssids", "roamed")) if wr else None,
        "speed": _speed(info.get("speed")),
    }


def _speed(sp):
    if not sp:
        return None
    if sp.get("error"):
        return {"error": sp["error"]}
    out = {"server": f"{sp.get('server')} ({sp.get('colo')})",
           "idle_latency_ms": (sp.get("idle_latency") or {}).get("median_ms")}
    for k in ("download", "upload"):
        d = sp.get(k) or {}
        out[k] = {"mbps": d.get("mbps"), "peak_mbps": d.get("peak_mbps"), "mb": d.get("mb"),
                  "loaded_latency_ms": (d.get("loaded_latency") or {}).get("median_ms"),
                  "latency_increase_ms": d.get("latency_increase_ms")}
    return out


def _hop(h):
    s = f"{h['hop']} {h.get('ip') or '*'}"
    if h.get("asn"):
        s += f" [{h['asn']}]"
    if h.get("ip"):
        s += (f" loss={h.get('loss_pct')}% snt={h.get('sent')} avg={h.get('avg_ms')} "
              f"best={h.get('min_ms')} max={h.get('max_ms')} stdev={h.get('stdev_ms')}")
    if h.get("flags"):
        s += " " + ",".join(h["flags"])
    return s


def _target(d):
    out = {}
    if "page" in d:
        out["page"] = _pick(d["page"], ("status", "ttfb_ms", "fcp_ms", "lcp_ms", "dcl_ms", "load_ms",
                                        "fully_loaded_ms", "load_timeout", "login_page", "session", "final_url", "requests", "bytes", "domains",
                                        "failed_count", "success", "attempts", "error"))
        if d["page"].get("failed"):
            out["page"]["failed"] = [f"{f['error']} {f['url'][:80]}" for f in d["page"]["failed"][:5]]
        if d["page"].get("slowest"):
            out["page"]["slowest"] = [f"{s['ms']}ms {s['url'][:80]}" for s in d["page"]["slowest"][:3]]
    if "http" in d:
        out["http"] = _pick(d["http"], ("status", "dns_ms", "tcp_ms", "tls_ms", "ttfb_ms", "total_ms",
                                        "mbps", "bytes", "success", "attempts", "remote_ip",
                                        "cert_issuer", "cert_error", "location", "dns_via", "error"))
    for k in ("ping", "tcp"):
        if k in d:
            out[k] = _pick(d[k], ("loss_pct", "avg_ms", "max_ms", "jitter_ms", "proxy_suspected", "error"))
    if isinstance(d.get("dns"), list):
        out["dns"] = [f"{r['resolver']}({r['role']}) {r['ms']}ms -> {','.join(r['answers'][:3])}"
                      if not r.get("error") else f"{r['resolver']}({r['role']}) ERROR {r['error']}"
                      for r in d["dns"]]
    if "mtr" in d:
        m = d["mtr"]
        out["mtr"] = {"reached": m.get("reached"), "hops": [_hop(h) for h in m.get("hops", [])]} \
            if "hops" in m else _pick(m, ("error",))
    return out


def compact(series, target=None):
    c = compare(series)
    targets = {t: {sk: _target(v) for sk, v in by_s.items()}
               for t, by_s in c["targets"].items() if target is None or t == target}
    return {"links": [_link(s) for s in c["series"]], "targets": targets}


def run_list(limit=20):
    return [{"id": r["id"], "time": r["created_at"], "name": r["name"], "notes": r["notes"],
             "status": r["status"], "targets": len(r["targets"]),
             "links": [f"{l['label']} ({l.get('isp') or '?'}, {l.get('public_ip') or '?'})" for l in r["links"]]}
            for r in db.list_runs()[:limit]]


ANALYSIS_PROMPT = """You are a network engineer analysing results from "ISP Compare", a tool that
tests the same apps over several uplinks (e.g. office ISP vs phone tethering) from one laptop.
Users complain office internet is slow while tethering is fine.

Data notes: times in ms; "page" = real headless-Chrome page load through that link (cold cache):
fcp = first paint, lcp = main content visible (best "feels loaded" indicator), load = load event,
fully_loaded = network idle, plus request/domain counts and failed requests (blocked resources);
http phases dns/tcp/tls/ttfb (server wait)/total are medians of repeats;
gateway_ping = laptop->first-hop latency (local Wi-Fi/LAN health); wifi_during_run = RSSI sampled
every 5s; mtr hops are "hop ip [ASN] loss avg max flags" - 'icmp-ratelimit?' loss that does not
carry to the destination is usually harmless; 'loss->dest' is real. cert_issuer differing between
links (e.g. Fortinet) means SSL inspection. DNS answers differing between resolvers/links means a
different CDN edge was chosen. dns_via="os" means the link's own DNS failed/refused and the Windows
resolver (which may answer via a VPN adapter's DNS) was used. tcp.proxy_suspected=true means a
connection to a closed port succeeded, i.e. a middlebox (e.g. FortiGate proxy-mode inspection)
terminates TCP locally: tcp_ms/tcp-ping then measure laptop->firewall, real path delay moves into
tls/ttfb, and the proxy itself is a candidate cause of slowness. links[].speed = per-link
throughput to speed.cloudflare.com (PoP in server, e.g. CGK/SIN; 4 parallel streams): Mbps
down/up plus HTTP latency idle vs during each transfer - latency_increase_ms > ~100 is bufferbloat
(link feels slow under load even with good Mbps).

Write a concise diagnosis in Markdown:
1. **Verdict** - one or two sentences: which link is better, by how much, and the most likely cause.
2. **Evidence** - bullets with the specific numbers that support it (local vs upstream, worst targets,
   the hop/ASN where latency or loss starts, DNS/CDN, TLS/SSL-inspection, Wi-Fi signal/roaming).
3. **Next steps** - concrete checks or fixes (e.g. FortiGate SD-WAN/SSL inspection policy, ISP
   ticket with the hop evidence, DNS change, AP/RSSI). Say what data is missing if inconclusive.
Don't restate all the data; be specific and short.

DATA (JSON):
"""

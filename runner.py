"""Executes a run: every target x every link x every check.

Links run in parallel (they're independent uplinks); targets within a link run
on a small worker pool so one slow app doesn't block the rest.
"""
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import db
import links as linkmod
from probes import dns_probe, http_probe, icmp, mtr, speedtest, tcp_ping

DEFAULTS = {
    "checks": ["page", "http", "dns", "ping", "tcp", "mtr", "speed"],
    "page_repeats": 2,
    "http_repeats": 3,
    "ping_count": 10,
    "gateway_ping_count": 20,
    "tcp_count": 5,
    "mtr_cycles": 10,
    "max_hops": 30,
    "workers_per_link": 3,
    "page_session": "",    # saved login (data/sessions/<name>.json) for page loads
    "speed_seconds": 10,   # per direction
    "speed_streams": 4,
    "speed_max_mb": 200,   # per direction, caps data use on metered tethering
}

# allowed range per numeric setting (empty / 0 / negative values would crash the probes)
LIMITS = {
    "page_repeats": (1, 10, "Page loads"), "http_repeats": (1, 20, "HTTP repeats"),
    "ping_count": (1, 100, "Ping count"), "gateway_ping_count": (1, 100, "Gateway ping count"),
    "tcp_count": (1, 50, "TCP ping count"), "mtr_cycles": (1, 100, "MTR cycles"),
    "max_hops": (1, 64, "Max hops"), "workers_per_link": (1, 8, "Workers per link"),
    "speed_seconds": (3, 60, "Speed test seconds"), "speed_streams": (1, 16, "Speed test streams"),
    "speed_max_mb": (1, 2000, "Speed test MB cap"),
}


def clean_settings(raw):
    """Defaults + the user's settings, validated. Raises ValueError with a readable message."""
    if not isinstance(raw, dict):
        raise ValueError("settings must be an object")
    s = dict(DEFAULTS)
    for k, v in raw.items():
        if k in LIMITS:
            lo, hi, name = LIMITS[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or not lo <= v <= hi:
                raise ValueError(f"{name} must be a whole number from {lo} to {hi}")
            s[k] = int(v)
        elif k == "checks":
            if not isinstance(v, list) or not v or any(c not in DEFAULTS["checks"] for c in v):
                raise ValueError("tick at least one check")
            s[k] = list(dict.fromkeys(v))
        elif k == "page_session":
            if not isinstance(v, str):
                raise ValueError("invalid login session")
            if v:
                from probes import login_session
                login_session.path(v)  # validates the name
            s[k] = v
        # unknown keys are ignored
    return s


_speed_lock = threading.Lock()   # one link saturated at a time
progress = {}  # run_id -> {"total", "done", "active": set, "log": [], "cancel": bool}


def _log(run_id, msg):
    p = progress[run_id]
    p["log"].append(msg)
    del p["log"][:-200]


def _probe_target(run_id, link, target, s):
    p = progress[run_id]
    label, src = link["label"], link.get("src_ip")
    u = urlsplit(target)
    host = u.hostname
    port = u.port or (443 if u.scheme == "https" else 80)
    key = f"{label} · {host}"
    p["active"].add(key)

    def step(kind, fn):
        if kind not in s["checks"] or p["cancel"]:
            return
        try:
            data = fn()
        except Exception as e:
            data = {"error": f"{type(e).__name__}: {e}"}
            _log(run_id, f"[{label}] {kind} {host}: {data['error']}")
        db.save_result(run_id, label, target, kind, data)
        p["done"] += 1

    try:
        ip = http_probe.resolve(host, src, link.get("dns"))[0]
    except Exception as e:
        ip = None
        _log(run_id, f"[{label}] resolve {host} failed: {e}")

    step("http", lambda: http_probe.probe(target, src, link.get("dns"), s["http_repeats"]))
    step("dns", lambda: dns_probe.dns_probe(host, src, link.get("dns")))
    if ip:
        step("ping", lambda: icmp.ping(ip, src, s["ping_count"]))
        step("tcp", lambda: tcp_ping.tcp_ping(ip, port, src, s["tcp_count"]))
        step("mtr", lambda: mtr.mtr(ip, src, s["mtr_cycles"], s["max_hops"]))
    else:
        for k in ("ping", "tcp", "mtr"):
            step(k, lambda: {"error": "host did not resolve"})
    p["active"].discard(key)


def _safe(run_id, label, what, fn, default=None):
    """Link setup steps must never kill the link's tests -- log and carry on."""
    try:
        return fn()
    except Exception as e:
        _log(run_id, f"[{label}] {what} failed: {type(e).__name__}: {e}")
        progress[run_id]["link_errors"] += 1
        return default


def _page_loads(run_id, link, targets, s):
    """Real browser loads, one target at a time (after the other checks) so page
    downloads don't compete with each other or with the latency probes."""
    p, label = progress[run_id], link["label"]
    try:
        from probes.page_load import PageLoader   # optional dependency (playwright)
        from probes import login_session
        state = None
        if s.get("page_session"):
            sp = login_session.path(s["page_session"])
            if not sp.exists():
                raise FileNotFoundError(f"login session '{s['page_session']}' not found")
            state = str(sp)
        loader = PageLoader(link.get("src_ip"), link.get("dns"), state)
        loader.session_name = s.get("page_session") or None
    except Exception as e:
        err = f"browser start failed: {type(e).__name__}: {e}"
        _log(run_id, f"[{label}] {err}")
        for t in targets:
            db.save_result(run_id, label, t, "page", {"error": err})
            p["done"] += 1
        return
    try:
        for t in targets:
            if p["cancel"]:
                break
            key = f"{label} · page {urlsplit(t).hostname}"
            p["active"].add(key)
            try:
                data = loader.probe(t, s["page_repeats"])
            except Exception as e:
                data = {"error": f"{type(e).__name__}: {e}"}
            if data.get("error"):
                _log(run_id, f"[{label}] page {urlsplit(t).hostname}: {data['error']}")
            db.save_result(run_id, label, t, "page", data)
            p["done"] += 1
            p["active"].discard(key)
    finally:
        loader.close()


def _speed(run_id, link, s):
    """Per-link throughput, last (so it can't skew the latency checks) and one
    link at a time (so links don't compete for the laptop's CPU / Wi-Fi radio)."""
    p, label = progress[run_id], link["label"]
    with _speed_lock:
        if p["cancel"]:
            return None
        p["active"].add(f"{label} · speed test")
        try:
            r = speedtest.speedtest(link.get("src_ip"), link.get("dns"), s["speed_seconds"],
                                    s["speed_streams"], s["speed_max_mb"])
        except Exception as e:
            r = {"error": f"{type(e).__name__}: {e}"}
        p["active"].discard(f"{label} · speed test")
        p["done"] += 1
    _log(run_id, f"[{label}] speed test: " + (r.get("error") or
         f"down {r['download_mbps']} / up {r['upload_mbps']} Mbps, latency idle "
         f"{(r['idle_latency'] or {}).get('median_ms')} ms, loaded +{r['download']['latency_increase_ms']} ms ({r['colo']})"))
    return r


def _run_link(run_id, link, targets, s):
    label, src = link["label"], link.get("src_ip")
    iface = _safe(run_id, label, "interface lookup",
                  lambda: linkmod.interface_for(src) if src else linkmod.default_interface())
    if src and not iface:
        _log(run_id, f"[{label}] source IP {src} is not on any interface (network changed?) - results will fail")
        progress[run_id]["link_errors"] += 1
    if not link.get("dns"):
        link["dns"] = iface["dns"] if iface else []
    link["iface"] = iface["alias"] if iface else link.get("iface")
    link.update({k: v for k, v in (_safe(run_id, label, "public IP lookup",
                                         lambda: linkmod.public_info(src), {}) or {}).items() if k != "error"})
    info = {"interface": iface}
    # Gateway latency vs internet latency separates a local (Wi-Fi/LAN) problem
    # from an upstream (ISP) one. Measured before load so it's a clean baseline.
    if iface and iface.get("gateway"):
        info["gateway_ping"] = _safe(run_id, label, "gateway ping",
                                     lambda: icmp.ping(iface["gateway"], src, s["gateway_ping_count"]))
    _log(run_id, f"[{label}] {link['iface']} ({iface and iface['media']}) src={src or 'default route'} "
                 f"public={link.get('public_ip')} isp={link.get('isp')} "
                 f"gw_avg={info.get('gateway_ping', {}).get('avg_ms')}ms")
    sampler = _safe(run_id, label, "Wi-Fi sampler",
                    lambda: linkmod.WifiSampler(iface["alias"]).start()
                    if iface and iface.get("wifi") else None)
    link["info"] = info
    db.save_link(run_id, link)
    try:
        with ThreadPoolExecutor(max_workers=s["workers_per_link"]) as pool:
            for f in [pool.submit(_probe_target, run_id, link, t, s) for t in targets]:
                f.result()
        if "page" in s["checks"]:
            _page_loads(run_id, link, targets, s)
        if "speed" in s["checks"]:
            info["speed"] = _speed(run_id, link, s)
    finally:
        if sampler:
            info["wifi_during_run"] = sampler.stop()
        db.save_link(run_id, link)


def start(name, notes, targets, link_list, settings=None):
    s = clean_settings(settings or {})
    targets = list(dict.fromkeys(http_probe.check_target(t) for t in targets if t.strip()))
    if not targets:
        raise ValueError("add at least one target")
    run_id = db.create_run(name, notes, s, targets)
    per_target = [c for c in s["checks"] if c != "speed"]
    progress[run_id] = {"total": len(link_list) * (len(targets) * len(per_target) + ("speed" in s["checks"])),
                        "done": 0, "active": set(), "log": [], "cancel": False, "link_errors": 0}

    def link_thread(link):
        try:
            _run_link(run_id, link, targets, s)
        except Exception as e:
            _log(run_id, f"[{link['label']}] link test crashed: {type(e).__name__}: {e}")
            progress[run_id]["link_errors"] += 1
            db.save_link(run_id, link)  # keep the link selectable even with partial results

    def go():
        status = "done"
        try:
            threads = [threading.Thread(target=link_thread, args=(dict(l),)) for l in link_list]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            if progress[run_id]["cancel"]:
                status = "cancelled"
            elif progress[run_id]["done"] == 0:
                status = "error"
            elif progress[run_id]["link_errors"]:
                status = "partial"
        except Exception as e:
            _log(run_id, f"run failed: {e}")
            status = "error"
        db.finish_run(run_id, status)
        progress[run_id]["status"] = status

    threading.Thread(target=go, daemon=True).start()
    return run_id


def is_running(run_id):
    p = progress.get(run_id)
    return bool(p) and "status" not in p


def status(run_id):
    p = progress.get(run_id)
    if not p:
        return None
    return {"total": p["total"], "done": p["done"], "active": sorted(p["active"]),
            "log": p["log"][-50:], "status": p.get("status", "running")}

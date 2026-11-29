"""Self-check for a new machine (Windows / macOS / Android-Termux / Linux).

    python doctor.py

Prints what the platform layer sees and tries each probe once, so a problem on a
Mac or phone can be reported with this output. Read-only; sends a few pings,
DNS queries and one HTTPS request.
"""
import json
import time
import traceback

import netplat


def step(name, fn):
    t0 = time.perf_counter()
    try:
        r = fn()
        print(f"[ OK ] {name} ({(time.perf_counter() - t0) * 1000:.0f} ms): {json.dumps(r, default=str)[:600]}")
        return r
    except Exception as e:
        print(f"[FAIL] {name}: {type(e).__name__}: {e}")
        traceback.print_exc(limit=2)
        return None


print("platform:", netplat.capabilities())
step("default source IP", netplat.default_source_ip)
ifaces = step("adapters", netplat.adapters) or []
step("Wi-Fi", netplat.wifi_status)
if netplat.PLATFORM == "android":
    step("mobile network", netplat.cell_status)

import links  # noqa: E402
lst = step("usable links", links.list_interfaces) or []
src = (lst[0]["ip"] if lst else None)
dns = (lst[0]["dns"] if lst else [])

from probes import http_probe, icmp, mtr, tcp_ping  # noqa: E402
for s in ([None] + ([src] if src else [])):
    tag = f"src={s or 'default'}"
    step(f"ping 8.8.8.8 {tag}", lambda: icmp.ping("8.8.8.8", s, 3))
    step(f"TTL=1 reply (first hop) {tag}", lambda: icmp.echo("8.8.8.8", s, ttl=1))
    step(f"TCP 443 {tag}", lambda: tcp_ping.tcp_ping("1.1.1.1", 443, s, 2))
    step(f"DNS 1.1.1.1 {tag}", lambda: http_probe.query_a("github.com", "1.1.1.1", s))
    step(f"HTTPS {tag}", lambda: {k: v for k, v in http_probe.request_once("https://www.google.com/", s, dns).items()
                                  if k in ("status", "total_ms", "error", "dns_via")})
step("MTR 1.1.1.1 (3 cycles)", lambda: [(h["hop"], h["ip"], h["loss_pct"], h["avg_ms"])
                                        for h in mtr.mtr("1.1.1.1", src, 3, 15)["hops"]])
if len(lst) > 1 and netplat.MULTI_LINK:
    for l in lst:   # each link should show its own ISP
        step(f"public IP via {l['alias']} ({l['ip']})", lambda: links.public_info(l["ip"]))
print("page load available:", netplat.capabilities()["page_load"])

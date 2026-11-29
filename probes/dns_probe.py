"""Resolve a host through several resolvers over one link.

Different answers between resolvers usually mean CDN geo-mapping differs
(e.g. ISP DNS hands out a far-away edge) -- a common "office slow" cause.
"""
import time

import netplat
from probes.http_probe import os_resolve, query_a

PUBLIC_RESOLVERS = ["8.8.8.8", "1.1.1.1"]


def dns_probe(host, src_ip=None, link_dns=None, timeout=3):
    out = []
    for ns in list(dict.fromkeys(list(link_dns or []) + PUBLIC_RESOLVERS)):
        row = {"resolver": ns, "role": "link" if ns in (link_dns or []) else "public",
               "ms": None, "answers": [], "error": None}
        t0 = time.perf_counter()
        try:
            ans = query_a(host, ns, src_ip, timeout)
            row["ms"] = round((time.perf_counter() - t0) * 1000, 2)
            row["answers"] = sorted(ans)
        except Exception as e:
            row["error"] = f"{type(e).__name__}: {e}"
        out.append(row)
    # what the browser gets: the OS resolver (on Windows: across all adapters incl. VPN)
    row = {"resolver": "Windows resolver" if netplat.PLATFORM == "windows" else "OS resolver", "role": "os", "ms": None, "answers": [], "error": None}
    try:
        ip, ms = os_resolve(host)
        row.update(ms=round(ms, 2), answers=[ip])
    except OSError as e:
        row["error"] = f"{type(e).__name__}: {e}"
    out.append(row)
    return out

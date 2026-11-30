"""MTR: repeated TTL-stepped ICMP probes, per-hop stats (Loss%, Snt, Last, Avg,
Best, Wrst, StDev, jitter) + rDNS/ASN.

`Mtr` collects cycles; `mtr()` runs a fixed number of cycles (batch test),
`LiveMtr` keeps cycling in a thread until stopped (Live MTR tab).
"""
import ipaddress
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import dns.resolver
import dns.reversename

from probes.icmp import IP_SUCCESS, IP_TTL_EXPIRED_TRANSIT, echo, summarize

JUMP_MS = 30  # latency increase vs previous hop that gets flagged


def _resolver():
    # explicit public resolvers: the OS list may include DNS of a dead interface
    r = dns.resolver.Resolver(configure=False)
    r.nameservers = ["1.1.1.1", "8.8.8.8"]
    r.lifetime = 3
    return r


@lru_cache(maxsize=4096)
def rdns(ip):
    try:
        return _resolver().resolve(dns.reversename.from_address(ip), "PTR")[0].to_text().rstrip(".")
    except Exception:
        return None


@lru_cache(maxsize=4096)
def asn_info(ip):
    """ASN + owner via Team Cymru DNS. Private/CGNAT addresses return None."""
    try:
        if not ipaddress.ip_address(ip).is_global:
            return None
        rev = ".".join(reversed(ip.split(".")))
        txt = _resolver().resolve(f"{rev}.origin.asn.cymru.com", "TXT")[0].to_text().strip('"')
        asn = txt.split("|")[0].strip().split()[0]
        name = _resolver().resolve(f"AS{asn}.asn.cymru.com", "TXT")[0].to_text().strip('"')
        return f"AS{asn} {name.split('|')[-1].strip()}"
    except Exception:
        return None


# Non-blocking name lookups for live view: first snapshot shows the IP only,
# later ones fill in host/ASN once the background lookup finishes.
_names = {}
_name_pool = ThreadPoolExecutor(max_workers=8)


def _names_async(ip):
    if ip not in _names:
        _names[ip] = None
        _name_pool.submit(lambda: _names.__setitem__(ip, (rdns(ip), asn_info(ip))))
    return _names[ip] or (None, None)


class Mtr:
    def __init__(self, dst_ip, src_ip=None, max_hops=30, timeout_ms=1000):
        self.dst_ip, self.src_ip = dst_ip, src_ip
        self.timeout_ms = timeout_ms
        self.path_len = max_hops
        self.hops = {}  # ttl -> {"addrs": {ip: count}, "rtts": [ms | None]}
        self.cycles = 0
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=max_hops)

    def cycle(self):
        """One probe to every TTL in parallel (like one mtr round)."""
        futs = {ttl: self.pool.submit(echo, self.dst_ip, self.src_ip, ttl, self.timeout_ms)
                for ttl in range(1, self.path_len + 1)}
        with self.lock:
            for ttl, f in futs.items():
                r = f.result()
                h = self.hops.setdefault(ttl, {"addrs": {}, "rtts": []})
                ok = r["status"] in (IP_SUCCESS, IP_TTL_EXPIRED_TRANSIT)
                h["rtts"].append(r["rtt_ms"] if ok else None)
                if ok and r["addr"]:
                    h["addrs"][r["addr"]] = h["addrs"].get(r["addr"], 0) + 1
                if r["status"] == IP_SUCCESS and ttl < self.path_len:
                    self.path_len = ttl  # destination reached; don't probe further
            self.cycles += 1

    def close(self):
        self.pool.shutdown(wait=False)

    def snapshot(self, live=False):
        with self.lock:
            hops = {t: {"addrs": dict(h["addrs"]), "rtts": list(h["rtts"])} for t, h in self.hops.items()}
            path_len, cycles = self.path_len, self.cycles
        rows = []
        for ttl in range(1, path_len + 1):
            h = hops.get(ttl)
            if not h:
                continue
            stats = summarize(h["rtts"], len(h["rtts"]))
            addr = max(h["addrs"], key=h["addrs"].get) if h["addrs"] else None
            ok = [r for r in h["rtts"] if r is not None]
            host, asn = (_names_async(addr) if live else (rdns(addr), asn_info(addr))) if addr else (None, None)
            rows.append({"hop": ttl, "ip": addr, "other_ips": [a for a in h["addrs"] if a != addr],
                         "host": host, "asn": asn, "last_ms": h["rtts"][-1] if h["rtts"] else None,
                         "stdev_ms": round(statistics.pstdev(ok), 2) if len(ok) > 1 else None,
                         **stats})
        # trailing all-timeout hops when destination never answered add nothing
        while len(rows) > 1 and rows[-1]["ip"] is None and rows[-2]["ip"] is None:
            rows.pop()
        _flag(rows)
        reached = bool(rows) and rows[-1]["ip"] == self.dst_ip
        return {"dst": self.dst_ip, "reached": reached, "cycles": cycles, "hops": rows}


def mtr(dst_ip, src_ip=None, cycles=10, max_hops=30, timeout_ms=1000, interval=0.5):
    m = Mtr(dst_ip, src_ip, max_hops, timeout_ms)
    try:
        for c in range(cycles):
            m.cycle()
            if c < cycles - 1:
                time.sleep(interval)
        return m.snapshot()
    finally:
        m.close()


class LiveMtr:
    """Cycles an Mtr in a background thread until stopped or max_seconds."""

    def __init__(self, dst_ip, src_ip=None, interval=1.0, max_hops=30, max_seconds=3600):
        self.mtr = Mtr(dst_ip, src_ip, max_hops)
        self.interval, self.max_seconds = interval, max_seconds
        self.started = time.time()
        self.error = None
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def _loop(self):
        try:
            while not self._stop.is_set() and time.time() - self.started < self.max_seconds:
                t0 = time.time()
                self.mtr.cycle()
                self._stop.wait(max(0.0, self.interval - (time.time() - t0)))
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
        finally:
            self._stop.set()
            self.mtr.close()  # auto-stop (max_seconds) must free the per-hop probe threads too

    @property
    def running(self):
        return not self._stop.is_set()

    def stop(self):
        self._stop.set()
        self._t.join(timeout=5)
        self.mtr.close()

    def snapshot(self, final=False):
        snap = self.mtr.snapshot(live=not final)
        snap.update(running=self.running, elapsed_s=round(time.time() - self.started), error=self.error)
        return snap


def _flag(rows):
    """Mark latency jumps, and loss that persists to the final hop (real loss,
    as opposed to a router just rate-limiting ICMP replies to itself)."""
    # last hop that answers at all; a destination that blocks ICMP (100% loss) must
    # not make every lossy hop before it look like real loss
    answering = [r for r in rows if r["ip"]]
    final_loss = answering[-1]["loss_pct"] if answering else 0
    prev = None
    for r in rows:
        flags = []
        if r["avg_ms"] is not None and prev is not None and r["avg_ms"] - prev >= JUMP_MS:
            flags.append(f"+{round(r['avg_ms'] - prev)}ms")
        if r["loss_pct"] and r["ip"] and final_loss and final_loss > 0:
            flags.append("loss→dest")
        elif r["loss_pct"] and r["ip"]:
            flags.append("icmp-ratelimit?")
        r["flags"] = flags
        if r["avg_ms"] is not None:
            prev = r["avg_ms"]

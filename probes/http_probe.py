"""HTTP(S) request with per-phase timing, bound to a source IP.

Phases: DNS -> TCP connect -> TLS handshake -> TTFB -> total (body read).
Redirects are not followed; status + Location are recorded instead.
"""
import socket
import ssl
import statistics
import time
from urllib.parse import urlsplit

import dns.message
import dns.query
import dns.rcode
import dns.rdatatype

import netplat

MAX_BODY = 20 * 1024 * 1024
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) isp-compare/1.0"


def normalize_target(t):
    t = t.strip()
    if "://" not in t:
        t = "https://" + t
    u = urlsplit(t)
    return t if u.path else t + "/"


def check_target(t):
    """normalize_target + reject what every probe would fail on (bad scheme/host/port)."""
    raw = t.strip()
    if not raw or len(raw) > 2000 or any(c.isspace() for c in raw):
        raise ValueError(f"invalid target: {raw[:80]!r}")
    n = normalize_target(raw)
    u = urlsplit(n)
    if u.scheme not in ("http", "https"):
        raise ValueError(f"{raw}: only http:// or https:// targets")
    if not u.hostname:
        raise ValueError(f"{raw}: no host name")
    try:
        u.port
    except ValueError:
        raise ValueError(f"{raw}: port must be a number 1-65535") from None
    if u.port == 0:
        raise ValueError(f"{raw}: port must be a number 1-65535")
    return n


def os_resolve(host):
    """OS resolver (what the browser uses): on Windows it queries every interface's
    DNS incl. VPN adapters, so it can succeed where the link's own DNS is refused."""
    t0 = time.perf_counter()
    ip = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    return ip, (time.perf_counter() - t0) * 1000


def query_a(host, ns, src_ip=None, timeout=3):
    """A records from one DNS server, sent out the given link (UDP, TCP if truncated)."""
    q = dns.message.make_query(host, "A")
    u = netplat.bind(socket.socket(socket.AF_INET, socket.SOCK_DGRAM), src_ip)
    t = netplat.bind(socket.socket(socket.AF_INET, socket.SOCK_STREAM), src_ip)
    u.setblocking(False)
    t.setblocking(False)
    try:
        r, _ = dns.query.udp_with_fallback(q, ns, timeout=timeout, udp_sock=u, tcp_sock=t)
    finally:
        u.close()
        t.close()
    if r.rcode() != dns.rcode.NOERROR:
        raise RuntimeError(f"{ns}: {dns.rcode.to_text(r.rcode())}")
    ips = [a.to_text() for rr in r.answer if rr.rdtype == dns.rdatatype.A for a in rr]
    if not ips:
        raise RuntimeError(f"{ns}: no A record")
    return ips


def resolve(host, src_ip=None, nameservers=None, timeout=3):
    """Resolve A record through the link's own DNS, then 8.8.8.8, then the OS
    resolver; returns (ip, ms, server)."""
    try:
        socket.inet_aton(host)
        return host, 0.0, None
    except OSError:
        pass
    servers = list(nameservers or []) + ["8.8.8.8"]
    last = None
    for ns in servers:
        t0 = time.perf_counter()
        try:
            return query_a(host, ns, src_ip, timeout)[0], (time.perf_counter() - t0) * 1000, ns
        except Exception as e:
            last = e
    try:
        ip, ms = os_resolve(host)
        return ip, ms, "os"
    except OSError as e:
        raise RuntimeError(f"DNS failed for {host}: {last}; OS resolver: {e}")


def _connect(ip, port, src_ip, timeout):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    netplat.bind(s, src_ip)
    s.connect((ip, port))
    return s


def _cert_issuer(ss):
    try:
        issuer = dict(x[0] for x in ss.getpeercert().get("issuer", ()))
        return issuer.get("organizationName") or issuer.get("commonName")
    except Exception:
        return None


def request_once(url, src_ip=None, nameservers=None, timeout=15, max_body=MAX_BODY):
    u = urlsplit(url)
    host, https = u.hostname, u.scheme == "https"
    port = u.port or (443 if https else 80)
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    r = {"url": url, "ok": False, "error": None, "dns_ms": None, "tcp_ms": None,
         "tls_ms": None, "ttfb_ms": None, "total_ms": None, "status": None,
         "bytes": 0, "mbps": None, "remote_ip": None, "location": None,
         "tls_version": None, "cert_issuer": None, "cert_error": None, "dns_via": None}
    t_start = time.perf_counter()
    sock = None
    try:
        ip, r["dns_ms"], r["dns_via"] = resolve(host, src_ip, nameservers)
        r["remote_ip"] = ip
        t0 = time.perf_counter()
        sock = _connect(ip, port, src_ip, timeout)
        r["tcp_ms"] = (time.perf_counter() - t0) * 1000
        if https:
            ctx = ssl.create_default_context()
            t0 = time.perf_counter()
            try:
                sock = ctx.wrap_socket(sock, server_hostname=host)
            except ssl.SSLCertVerificationError as e:
                # Untrusted cert (e.g. SSL inspection with unknown CA): note it, retry unverified
                r["cert_error"] = e.verify_message
                sock = _connect(ip, port, src_ip, timeout)
                ctx = ssl._create_unverified_context()
                t0 = time.perf_counter()
                sock = ctx.wrap_socket(sock, server_hostname=host)
            r["tls_ms"] = (time.perf_counter() - t0) * 1000
            r["tls_version"] = sock.version()
            r["cert_issuer"] = _cert_issuer(sock)
        req = (f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: {UA}\r\n"
               "Accept: */*\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n")
        t_req = time.perf_counter()
        sock.sendall(req.encode())
        first = sock.recv(65536)
        t_first = time.perf_counter()
        r["ttfb_ms"] = (t_first - t_req) * 1000
        buf = bytearray(first)
        while first and len(buf) < max_body:
            first = sock.recv(65536)
            buf += first
        t_end = time.perf_counter()
        r["total_ms"] = (t_end - t_start) * 1000
        r["bytes"] = len(buf)
        head = bytes(buf[:buf.find(b"\r\n\r\n")]).decode("latin-1", "replace")
        lines = head.split("\r\n")
        r["status"] = int(lines[0].split()[1]) if lines and len(lines[0].split()) > 1 else None
        for ln in lines[1:]:
            if ln.lower().startswith("location:"):
                r["location"] = ln.split(":", 1)[1].strip()
        dl = t_end - t_first
        if dl > 0.05 and len(buf) > 256 * 1024:
            r["mbps"] = round(len(buf) * 8 / dl / 1e6, 2)
        r["ok"] = True
        r["_body"] = bytes(buf[buf.find(b"\r\n\r\n") + 4:])
    except Exception as e:
        r["error"] = f"{type(e).__name__}: {e}"
        r["total_ms"] = (time.perf_counter() - t_start) * 1000
    finally:
        if sock:
            sock.close()
    for k in ("dns_ms", "tcp_ms", "tls_ms", "ttfb_ms", "total_ms"):
        if r[k] is not None:
            r[k] = round(r[k], 2)
    return r


def fetch_text(url, src_ip=None, timeout=10):
    r = request_once(url, src_ip=src_ip, timeout=timeout, max_body=1024 * 1024)
    if not r["ok"]:
        raise RuntimeError(r["error"])
    return r["_body"].decode("utf-8", "replace")


def probe(url, src_ip=None, nameservers=None, repeats=3, timeout=15):
    """Run the request `repeats` times; report median per phase plus raw samples."""
    samples = []
    for _ in range(repeats):
        s = request_once(url, src_ip, nameservers, timeout)
        s.pop("_body", None)
        samples.append(s)
    ok = [s for s in samples if s["ok"]]
    res = {"url": url, "attempts": repeats, "success": len(ok),
           "error": None if ok else samples[-1]["error"], "samples": samples}
    for k in ("dns_ms", "tcp_ms", "tls_ms", "ttfb_ms", "total_ms", "mbps"):
        vals = [s[k] for s in ok if s[k] is not None]
        res[k] = round(statistics.median(vals), 2) if vals else None
    if ok:
        last = ok[-1]
        for k in ("status", "bytes", "remote_ip", "location", "tls_version",
                  "cert_issuer", "cert_error", "dns_via"):
            res[k] = last[k]
    return res

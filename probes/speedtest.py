"""Throughput test (download / upload / latency under load) bound to a source IP.

Uses Cloudflare's speed test endpoints (same as speed.cloudflare.com):
GET /__down?bytes=N and POST /__up. Several parallel TCP streams, like a
browser speed test. Throughput is measured over a window after a warm-up
(skips TCP slow start). Upload counts bytes handed to the socket; the send
buffer is capped so that stays close to what actually left the laptop, and
the warm-up/window difference cancels the buffer's constant fill level.

Latency is measured idle and again while the link is saturated; a big rise
("bufferbloat") is a classic cause of "internet is slow" while plain ping looks fine.
"""
import socket
import ssl
import statistics
import threading
import time

import netplat
from probes.http_probe import UA, resolve

HOST = "speed.cloudflare.com"
DOWN_CHUNK = 25_000_000
UP_CHUNK = 4_000_000
SNDBUF = 256 * 1024


class _Conn:
    """Keep-alive HTTP/1.1 over TLS, socket bound to the link's source IP."""

    def __init__(self, ip, src_ip, timeout=10, sndbuf=None):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        if sndbuf:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, sndbuf)
        netplat.bind(s, src_ip)
        s.connect((ip, 443))
        try:
            self.s = ssl.create_default_context().wrap_socket(s, server_hostname=HOST)
        except ssl.SSLCertVerificationError:
            # SSL inspection with a CA this Python doesn't trust: still measure
            s = netplat.bind(socket.socket(socket.AF_INET, socket.SOCK_STREAM), src_ip)
            s.settimeout(timeout)
            s.connect((ip, 443))
            self.s = ssl._create_unverified_context().wrap_socket(s, server_hostname=HOST)
        self.buf = b""

    def _head(self):
        while b"\r\n\r\n" not in self.buf:
            d = self.s.recv(65536)
            if not d:
                raise ConnectionError("connection closed")
            self.buf += d
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        status = int(lines[0].split()[1])
        length = next((int(l.split(":", 1)[1]) for l in lines[1:]
                       if l.lower().startswith("content-length:")), 0)
        return status, length

    def body(self, length, on_data=None, stop=None):
        """Read `length` body bytes; False if stopped early (connection unusable)."""
        got = len(self.buf)
        if on_data and got:
            on_data(got)
        self.buf = b""
        while got < length:
            if stop and stop():
                return False
            d = self.s.recv(min(262144, length - got))
            if not d:
                raise ConnectionError("connection closed")
            got += len(d)
            if on_data:
                on_data(len(d))
        return True

    def get(self, path, on_data=None, stop=None):
        self.s.sendall(f"GET {path} HTTP/1.1\r\nHost: {HOST}\r\nUser-Agent: {UA}\r\n"
                       "Accept-Encoding: identity\r\n\r\n".encode())
        status, length = self._head()
        return status, self.body(length, on_data, stop)

    def post(self, path, size, on_data=None, stop=None):
        self.s.sendall(f"POST {path} HTTP/1.1\r\nHost: {HOST}\r\nUser-Agent: {UA}\r\n"
                       f"Content-Type: application/octet-stream\r\nContent-Length: {size}\r\n\r\n".encode())
        chunk = b"\0" * 65536
        sent = 0
        while sent < size:
            if stop and stop():
                return None, False
            n = min(len(chunk), size - sent)
            self.s.sendall(chunk[:n])
            sent += n
            if on_data:
                on_data(n)
        status, length = self._head()
        self.body(length)
        return status, True

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


def _latency(ip, src_ip, count=8, stop=None, gap=0.25):
    """Request/response time of an empty GET on a warm connection (no DNS/TCP/TLS)."""
    out = []
    c = _Conn(ip, src_ip)
    try:
        c.get("/__down?bytes=0")
        for _ in range(count):
            if stop and stop():
                break
            t0 = time.perf_counter()
            c.get("/__down?bytes=0")
            out.append((time.perf_counter() - t0) * 1000)
            time.sleep(gap)
    finally:
        c.close()
    return out


def _lat_stats(v):
    return {"median_ms": round(statistics.median(v), 1), "max_ms": round(max(v), 1),
            "jitter_ms": round(statistics.mean(abs(a - b) for a, b in zip(v, v[1:])), 1) if len(v) > 1 else 0,
            "samples": len(v)} if v else None


def _transfer(ip, src_ip, upload, streams, seconds, warmup, max_bytes):
    total = [0]
    lock = threading.Lock()
    end = time.perf_counter() + seconds
    stop_flag = threading.Event()
    stop = lambda: stop_flag.is_set() or time.perf_counter() >= end or total[0] >= max_bytes
    errors, loaded = [], []

    def count(n):
        with lock:
            total[0] += n

    def worker():
        c = None
        try:
            while not stop():
                if c is None:
                    c = _Conn(ip, src_ip, sndbuf=SNDBUF if upload else None)
                status, complete = (c.post("/__up", UP_CHUNK, count, stop) if upload
                                    else c.get(f"/__down?bytes={DOWN_CHUNK}", count, stop))
                if status and status >= 400:
                    raise RuntimeError(f"HTTP {status}")
                if not complete:
                    break
        except Exception as e:
            if not stop():
                errors.append(f"{type(e).__name__}: {e}")
        finally:
            if c:
                c.close()

    def lat_worker():
        time.sleep(warmup)
        try:
            loaded.extend(_latency(ip, src_ip, count=40, stop=stop))
        except Exception:
            pass

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(streams)]
    threads.append(threading.Thread(target=lat_worker, daemon=True))
    t0 = time.perf_counter()
    for t in threads:
        t.start()
    samples, last_b, last_t = [], 0, t0
    w_bytes = w_time = None
    while not stop():
        time.sleep(0.5)
        now, b = time.perf_counter(), total[0]
        samples.append(round((b - last_b) * 8 / (now - last_t) / 1e6, 1))
        last_b, last_t = b, now
        if w_bytes is None and now - t0 >= warmup:
            w_bytes, w_time = b, now
    t_end, b_end = time.perf_counter(), total[0]
    stop_flag.set()
    for t in threads:
        t.join(timeout=5)
    if w_bytes is None or t_end - w_time < 1:   # cap hit or link died during warm-up
        w_bytes, w_time = 0, t0
    mbps = (b_end - w_bytes) * 8 / (t_end - w_time) / 1e6 if b_end else None
    return {"mbps": round(mbps, 1) if mbps else None,
            "peak_mbps": max(samples) if samples else None,
            "mb": round(b_end / 1e6, 1), "seconds": round(t_end - t0, 1), "streams": streams,
            "samples_mbps": samples, "loaded_latency": _lat_stats(loaded),
            "error": errors[0] if errors and not b_end else None,
            "stream_errors": len(errors)}


def speedtest(src_ip=None, nameservers=None, seconds=10, streams=4, max_mb=300):
    ip, _, dns_via = resolve(HOST, src_ip, nameservers)
    r = {"server": HOST, "server_ip": ip, "dns_via": dns_via, "colo": None, "client_ip": None}
    try:   # which Cloudflare PoP we hit (CGK = Jakarta, SIN = Singapore...) and our egress IP
        c = _Conn(ip, src_ip)
        c.s.sendall(f"GET /cdn-cgi/trace HTTP/1.1\r\nHost: {HOST}\r\nUser-Agent: {UA}\r\n\r\n".encode())
        _, n = c._head()
        while len(c.buf) < n:
            c.buf += c.s.recv(65536)
        kv = dict(l.split("=", 1) for l in c.buf.decode().splitlines() if "=" in l)
        r["colo"], r["client_ip"] = kv.get("colo"), kv.get("ip")
        c.close()
    except Exception:
        pass
    r["idle_latency"] = _lat_stats(_latency(ip, src_ip))
    warmup = max(2.0, seconds * 0.25)
    r["download"] = _transfer(ip, src_ip, False, streams, seconds, warmup, max_mb * 1e6)
    r["upload"] = _transfer(ip, src_ip, True, streams, seconds, warmup, max_mb * 1e6)
    il = (r["idle_latency"] or {}).get("median_ms")
    for k in ("download", "upload"):
        ll = (r[k]["loaded_latency"] or {}).get("median_ms")
        r[k]["latency_increase_ms"] = round(ll - il, 1) if il is not None and ll is not None else None
    r["download_mbps"], r["upload_mbps"] = r["download"]["mbps"], r["upload"]["mbps"]
    if not r["download_mbps"] and not r["upload_mbps"]:
        r["error"] = r["download"]["error"] or r["upload"]["error"] or "no data transferred"
    return r

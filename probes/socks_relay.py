"""Minimal local SOCKS5 relay that sends every connection out one link.

Chrome can't bind to a source IP, so the page-load check points headless Chrome
at one of these (127.0.0.1:<random port>) per link. The relay resolves names with
the link's DNS (Chrome sends hostnames over SOCKS5) and connects from the link's
source IP, so the whole page load -- every script/image/API call -- uses that ISP.
UDP isn't relayed, so Chrome falls back from QUIC to TCP.
"""
import socket
import socketserver
import struct
import threading
import time

import netplat
from probes.http_probe import resolve


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        c = self.request
        c.settimeout(30)
        try:
            ver, n = c.recv(2)
            c.recv(n)                        # offered auth methods; we only do "no auth"
            c.sendall(b"\x05\x00")
            ver, cmd, _, atyp = c.recv(4)
            if atyp == 1:
                host = socket.inet_ntoa(c.recv(4))
            elif atyp == 3:
                host = c.recv(c.recv(1)[0]).decode()
            else:                            # IPv6 not supported by the probes
                c.sendall(b"\x05\x08\x00\x01" + b"\x00" * 6)
                return
            port = struct.unpack(">H", c.recv(2))[0]
            if cmd != 1:                     # CONNECT only
                c.sendall(b"\x05\x07\x00\x01" + b"\x00" * 6)
                return
            srv = self.server
            ip = srv.lookup(host)
            up = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            up.settimeout(15)
            netplat.bind(up, srv.src_ip)
            try:
                up.connect((ip, port))
            except OSError:
                c.sendall(b"\x05\x05\x00\x01" + b"\x00" * 6)   # connection refused/failed
                up.close()
                return
            c.sendall(b"\x05\x00\x00\x01" + socket.inet_aton("0.0.0.0") + b"\x00\x00")
            c.settimeout(None)
            up.settimeout(None)
            t = threading.Thread(target=_pipe, args=(up, c), daemon=True)
            t.start()
            _pipe(c, up)
            t.join(timeout=1)
        except Exception:
            pass
        finally:
            c.close()


def _pipe(src, dst):
    try:
        while data := src.recv(65536):
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class SocksRelay(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 512      # heavy pages open 100+ connections at once
    DNS_TTL = 60                  # like a browser's DNS cache

    def __init__(self, src_ip=None, dns=None):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.src_ip, self.dns = src_ip, dns
        self._dns_cache, self._dns_lock = {}, threading.Lock()
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def lookup(self, host):
        now = time.time()
        with self._dns_lock:
            hit = self._dns_cache.get(host)
        if hit and now - hit[1] < self.DNS_TTL:
            return hit[0]
        ip = resolve(host, self.src_ip, self.dns)[0]
        with self._dns_lock:
            self._dns_cache[host] = (ip, now)
        return ip

    @property
    def url(self):
        return f"socks5://127.0.0.1:{self.server_address[1]}"

    def close(self):
        self.shutdown()
        self.server_close()

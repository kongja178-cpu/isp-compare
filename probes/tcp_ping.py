"""TCP connect-time ping -- works where ICMP is filtered."""
import socket
import time

import netplat
from probes.icmp import summarize


def tcp_ping(ip, port=443, src_ip=None, count=5, interval=0.2, timeout=2):
    rtts = []
    for i in range(count):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            netplat.bind(s, src_ip)
            t0 = time.perf_counter()
            s.connect((ip, port))
            rtts.append((time.perf_counter() - t0) * 1000)
        except OSError:
            rtts.append(None)
        finally:
            s.close()
        if i < count - 1:
            time.sleep(interval)
    res = {"port": port, **summarize(rtts, count)}
    res["proxy_suspected"] = _canary(ip, src_ip)
    return res


def _canary(ip, src_ip, port=1, timeout=1.5):
    """Connect to a port no real server listens on. If it succeeds, a middlebox
    (firewall in proxy inspection mode / transparent proxy) is completing the
    TCP handshake itself, so TCP/TLS times measure the laptop->firewall leg."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        netplat.bind(s, src_ip)
        s.connect((ip, port))
        return True
    except OSError:
        return False
    finally:
        s.close()

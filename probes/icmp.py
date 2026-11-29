"""ICMP echo with source-address and TTL control, no admin rights.

Windows: iphlpapi IcmpSendEcho2Ex, which (unlike tracert) lets us pick the IPv4
source address -> ping/trace out a specific ISP link.
macOS / Linux / Android: unprivileged ICMP datagram sockets (what the system
`ping` uses), pinned to the link with netplat.bind. TTL-exceeded replies arrive
as normal datagrams on macOS and via the IP_RECVERR error queue on Linux/Android.
"""
import ctypes
import itertools
import os
import select
import socket
import statistics
import struct
import sys
import threading
import time

import netplat

IP_SUCCESS = 0
IP_TTL_EXPIRED_TRANSIT = 11013
IP_DEST_HOST_UNREACHABLE = 11003
IP_DEST_NET_UNREACHABLE = 11002
IP_DEST_PORT_UNREACHABLE = 11005
IP_REQ_TIMED_OUT = 11010


_PAYLOAD = b"isp-compare-probe" + b"\x00" * 15


def echo(dst_ip, src_ip=None, ttl=128, timeout_ms=1000):
    """Send one echo. Returns {status, addr, rtt_ms} (rtt None on timeout)."""
    if sys.platform == "win32":
        return _echo_windows(dst_ip, src_ip, ttl, timeout_ms)
    return _echo_dgram(dst_ip, src_ip, ttl, timeout_ms)


# ---------------------------------------------------------------- macOS / Linux / Android

_IDENT = os.getpid() & 0xFFFF
_seq = itertools.count(1)
_seq_lock = threading.Lock()
_LINUX = sys.platform.startswith("linux")
IP_RECVERR, MSG_ERRQUEUE, SO_EE_ORIGIN_ICMP = 11, 0x2000, 2
_UNREACH = {0: IP_DEST_NET_UNREACHABLE, 1: IP_DEST_HOST_UNREACHABLE, 3: IP_DEST_PORT_UNREACHABLE}


def _checksum(b):
    if len(b) % 2:
        b += b"\x00"
    s = sum(struct.unpack(f"!{len(b) // 2}H", b))
    s = (s >> 16) + (s & 0xFFFF)
    s += s >> 16
    return ~s & 0xFFFF


def _status(icmp_type, code):
    return IP_TTL_EXPIRED_TRANSIT if icmp_type == 11 else _UNREACH.get(code, IP_DEST_HOST_UNREACHABLE)


def _echo_dgram(dst_ip, src_ip, ttl, timeout_ms):
    with _seq_lock:
        seq = next(_seq) & 0xFFFF
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
    except PermissionError as e:
        raise RuntimeError("unprivileged ICMP sockets not allowed here "
                           "(Linux: sysctl net.ipv4.ping_group_range='0 2147483647')") from e
    try:
        netplat.bind(s, src_ip)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, ttl)
        if _LINUX:
            s.setsockopt(socket.IPPROTO_IP, IP_RECVERR, 1)
        s.setblocking(False)
        hdr = struct.pack("!BBHHH", 8, 0, 0, _IDENT, seq)
        pkt = struct.pack("!BBHHH", 8, 0, _checksum(hdr + _PAYLOAD), _IDENT, seq) + _PAYLOAD
        t0 = time.perf_counter()
        deadline = t0 + timeout_ms / 1000
        s.sendto(pkt, (dst_ip, 0))
        while True:
            left = deadline - time.perf_counter()
            if left <= 0 or not select.select([s], [], [], left)[0]:
                return {"status": IP_REQ_TIMED_OUT, "addr": None, "rtt_ms": None}
            rtt = round((time.perf_counter() - t0) * 1000, 2)
            if _LINUX:
                # ICMP errors (TTL exceeded / unreachable) for our echo
                try:
                    data, anc, _, _ = s.recvmsg(512, 512, MSG_ERRQUEUE)
                except (BlockingIOError, InterruptedError):
                    data = None
                if data is not None:
                    for lvl, typ, cd in anc:
                        if lvl == socket.IPPROTO_IP and typ == IP_RECVERR and len(cd) >= 24:
                            _, origin, etype, ecode = struct.unpack_from("=IBBB", cd)
                            if origin == SO_EE_ORIGIN_ICMP and (len(data) < 8 or struct.unpack_from("!H", data, 6)[0] == seq):
                                return {"status": _status(etype, ecode), "addr": socket.inet_ntoa(cd[20:24]), "rtt_ms": rtt}
                    continue
            try:
                data, addr = s.recvfrom(1500)
            except (BlockingIOError, InterruptedError):
                continue
            if data and data[0] >> 4 == 4:        # macOS includes the IP header
                data = data[(data[0] & 0x0F) * 4:]
            if len(data) < 8:
                continue
            itype = data[0]
            if itype == 0:
                ident, sq = struct.unpack_from("!HH", data, 4)
                # Linux rewrites the id to the socket's port and filters for us
                if sq == seq and (_LINUX or ident == _IDENT):
                    return {"status": IP_SUCCESS, "addr": addr[0], "rtt_ms": rtt}
            elif itype in (3, 11) and len(data) >= 36:   # macOS: error carries our header
                inner = data[8:]
                orig = inner[(inner[0] & 0x0F) * 4:][:8]
                if len(orig) == 8 and orig[0] == 8 and struct.unpack_from("!HH", orig, 4) == (_IDENT, seq):
                    return {"status": _status(itype, data[1]), "addr": addr[0], "rtt_ms": rtt}
    finally:
        s.close()


# ---------------------------------------------------------------- Windows

class IP_OPTION_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("Ttl", ctypes.c_ubyte),
        ("Tos", ctypes.c_ubyte),
        ("Flags", ctypes.c_ubyte),
        ("OptionsSize", ctypes.c_ubyte),
        ("OptionsData", ctypes.c_void_p),
    ]


class ICMP_ECHO_REPLY(ctypes.Structure):
    _fields_ = [
        ("Address", ctypes.c_ulong),
        ("Status", ctypes.c_ulong),
        ("RoundTripTime", ctypes.c_ulong),
        ("DataSize", ctypes.c_ushort),
        ("Reserved", ctypes.c_ushort),
        ("Data", ctypes.c_void_p),
        ("Options", IP_OPTION_INFORMATION),
    ]


if sys.platform == "win32":
    from ctypes import wintypes
    _iphlp = ctypes.WinDLL("iphlpapi", use_last_error=True)
    _iphlp.IcmpCreateFile.restype = wintypes.HANDLE
    _iphlp.IcmpCloseHandle.argtypes = [wintypes.HANDLE]
    _iphlp.IcmpSendEcho2Ex.restype = wintypes.DWORD
    _iphlp.IcmpSendEcho2Ex.argtypes = [
        wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p, wintypes.WORD,
        ctypes.POINTER(IP_OPTION_INFORMATION), ctypes.c_void_p, wintypes.DWORD,
        wintypes.DWORD,
    ]


def _ipaddr(ip):
    # IPAddr is the address in network byte order stored in a ULONG
    return struct.unpack("<I", socket.inet_aton(ip))[0] if ip else 0


def _ipstr(addr):
    return socket.inet_ntoa(struct.pack("<I", addr))


def _echo_windows(dst_ip, src_ip, ttl, timeout_ms):
    handle = _iphlp.IcmpCreateFile()
    try:
        opts = IP_OPTION_INFORMATION(Ttl=ttl)
        reply_buf = ctypes.create_string_buffer(
            ctypes.sizeof(ICMP_ECHO_REPLY) + len(_PAYLOAD) + 64)
        t0 = time.perf_counter()
        n = _iphlp.IcmpSendEcho2Ex(
            handle, None, None, None, _ipaddr(src_ip), _ipaddr(dst_ip),
            _PAYLOAD, len(_PAYLOAD), ctypes.byref(opts), reply_buf,
            len(reply_buf), timeout_ms)
        elapsed = (time.perf_counter() - t0) * 1000
        reply = ICMP_ECHO_REPLY.from_buffer_copy(reply_buf)
        if n == 0 and reply.Address == 0:
            return {"status": ctypes.get_last_error() or IP_REQ_TIMED_OUT,
                    "addr": None, "rtt_ms": None}
        status = reply.Status
        if status == IP_REQ_TIMED_OUT:
            return {"status": status, "addr": None, "rtt_ms": None}
        # RoundTripTime is integer ms; wall clock gives sub-ms resolution
        rtt = min(elapsed, reply.RoundTripTime + 1) if reply.RoundTripTime else elapsed
        return {"status": status, "addr": _ipstr(reply.Address), "rtt_ms": round(rtt, 2)}
    finally:
        _iphlp.IcmpCloseHandle(handle)


def summarize(rtts, sent):
    """loss/min/avg/max/jitter from a list of rtts (None = lost)."""
    ok = [r for r in rtts if r is not None]
    res = {"sent": sent, "recv": len(ok),
           "loss_pct": round(100 * (sent - len(ok)) / sent, 1) if sent else None,
           "min_ms": None, "avg_ms": None, "max_ms": None, "jitter_ms": None}
    if ok:
        res.update(min_ms=round(min(ok), 2), avg_ms=round(statistics.mean(ok), 2),
                   max_ms=round(max(ok), 2))
        if len(ok) > 1:
            res["jitter_ms"] = round(statistics.mean(
                abs(a - b) for a, b in zip(ok, ok[1:])), 2)
    return res


def ping(dst_ip, src_ip=None, count=10, interval=0.2, timeout_ms=1000):
    rtts = []
    for i in range(count):
        r = echo(dst_ip, src_ip, timeout_ms=timeout_ms)
        rtts.append(r["rtt_ms"] if r["status"] == IP_SUCCESS else None)
        if i < count - 1:
            time.sleep(interval)
    return summarize(rtts, count)

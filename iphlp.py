"""Fast IPv4 adapter enumeration via iphlpapi GetAdaptersAddresses (milliseconds,
vs ~10-20 s for the PowerShell NetTCPIP cmdlets)."""
import ctypes
import socket
import struct
from ctypes import wintypes

AF_INET = 2
GAA_FLAG_SKIP_ANYCAST = 0x2
GAA_FLAG_SKIP_MULTICAST = 0x4
GAA_FLAG_INCLUDE_GATEWAYS = 0x80
ERROR_BUFFER_OVERFLOW = 111
IF_OPER_UP = 1
IF_TYPE_ETHERNET = 6
IF_TYPE_WIFI = 71


class SOCKET_ADDRESS(ctypes.Structure):
    _fields_ = [("lpSockaddr", ctypes.c_void_p), ("iSockaddrLength", ctypes.c_int)]


class _ADDR(ctypes.Structure):
    """Common head of the unicast / DNS-server / gateway address list nodes."""


_ADDR._fields_ = [("Length", ctypes.c_ulong), ("Flags", ctypes.c_ulong),
                  ("Next", ctypes.POINTER(_ADDR)), ("Address", SOCKET_ADDRESS)]


class UNICAST(ctypes.Structure):
    pass


UNICAST._fields_ = [("Length", ctypes.c_ulong), ("Flags", ctypes.c_ulong),
                    ("Next", ctypes.POINTER(UNICAST)), ("Address", SOCKET_ADDRESS),
                    ("PrefixOrigin", ctypes.c_int), ("SuffixOrigin", ctypes.c_int),
                    ("DadState", ctypes.c_int), ("ValidLifetime", ctypes.c_ulong),
                    ("PreferredLifetime", ctypes.c_ulong), ("LeaseLifetime", ctypes.c_ulong),
                    ("OnLinkPrefixLength", ctypes.c_ubyte)]


class ADAPTER(ctypes.Structure):
    pass


ADAPTER._fields_ = [
    ("Length", ctypes.c_ulong), ("IfIndex", ctypes.c_ulong),
    ("Next", ctypes.POINTER(ADAPTER)), ("AdapterName", ctypes.c_char_p),
    ("FirstUnicastAddress", ctypes.POINTER(UNICAST)),
    ("FirstAnycastAddress", ctypes.c_void_p), ("FirstMulticastAddress", ctypes.c_void_p),
    ("FirstDnsServerAddress", ctypes.POINTER(_ADDR)),
    ("DnsSuffix", ctypes.c_wchar_p), ("Description", ctypes.c_wchar_p),
    ("FriendlyName", ctypes.c_wchar_p),
    ("PhysicalAddress", ctypes.c_ubyte * 8), ("PhysicalAddressLength", ctypes.c_ulong),
    ("Flags", ctypes.c_ulong), ("Mtu", ctypes.c_ulong), ("IfType", ctypes.c_ulong),
    ("OperStatus", ctypes.c_int), ("Ipv6IfIndex", ctypes.c_ulong),
    ("ZoneIndices", ctypes.c_ulong * 16), ("FirstPrefix", ctypes.c_void_p),
    ("TransmitLinkSpeed", ctypes.c_ulonglong), ("ReceiveLinkSpeed", ctypes.c_ulonglong),
    ("FirstWinsServerAddress", ctypes.c_void_p),
    ("FirstGatewayAddress", ctypes.POINTER(_ADDR)),
    ("Ipv4Metric", ctypes.c_ulong), ("Ipv6Metric", ctypes.c_ulong),
]

_iphlp = ctypes.WinDLL("iphlpapi")
_iphlp.GetAdaptersAddresses.argtypes = [ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p,
                                        ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
_iphlp.SendARP.argtypes = [ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p,
                           ctypes.POINTER(ctypes.c_ulong)]


def _ipv4(sa):
    """IPv4 string from a SOCKET_ADDRESS, or None for other families."""
    if not sa.lpSockaddr:
        return None
    raw = ctypes.string_at(sa.lpSockaddr, 8)
    if struct.unpack("<H", raw[:2])[0] != AF_INET:
        return None
    return socket.inet_ntoa(raw[4:8])


def _walk(node):
    while node:
        yield node.contents
        node = node.contents.Next


def _speed(bps):
    if not bps or bps >= 0xFFFFFFFFFFFFFFFF:
        return None
    return f"{bps / 1e9:g} Gbps" if bps >= 1e9 else f"{bps / 1e6:g} Mbps"


def gateway_mac(gw, src):
    """ARP-cache (or ARP) lookup for the gateway's MAC."""
    mac = (ctypes.c_ulong * 2)()
    size = ctypes.c_ulong(6)
    dst = struct.unpack("<I", socket.inet_aton(gw))[0]
    s = struct.unpack("<I", socket.inet_aton(src))[0] if src else 0
    if _iphlp.SendARP(dst, s, mac, ctypes.byref(size)) != 0:
        return None
    return ":".join(f"{b:02x}" for b in bytes(mac)[:size.value])


def adapters():
    """Up IPv4 adapters: alias, desc, ip, prefix, gateway, mac, if_type, speed, dns, metric."""
    size = ctypes.c_ulong(16 * 1024)
    flags = GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST | GAA_FLAG_INCLUDE_GATEWAYS
    for _ in range(3):
        buf = ctypes.create_string_buffer(size.value)
        rc = _iphlp.GetAdaptersAddresses(AF_INET, flags, None, buf, ctypes.byref(size))
        if rc != ERROR_BUFFER_OVERFLOW:
            break
    if rc != 0:
        raise OSError(f"GetAdaptersAddresses failed: {rc}")
    out = []
    for a in _walk(ctypes.cast(buf, ctypes.POINTER(ADAPTER))):
        if a.OperStatus != IF_OPER_UP:
            continue
        uni = next(((ip, u.OnLinkPrefixLength) for u in _walk(a.FirstUnicastAddress)
                    if (ip := _ipv4(u.Address))), None)
        if not uni:
            continue
        out.append({
            "alias": a.FriendlyName, "desc": a.Description or "",
            "ip": uni[0], "prefix": uni[1],
            "gateway": next((g for x in _walk(a.FirstGatewayAddress) if (g := _ipv4(x.Address))), None),
            "mac": ":".join(f"{b:02x}" for b in a.PhysicalAddress[:a.PhysicalAddressLength]) or None,
            "if_type": a.IfType,
            "link_speed": _speed(a.TransmitLinkSpeed),
            "dns": [d for x in _walk(a.FirstDnsServerAddress) if (d := _ipv4(x.Address))],
            "metric": a.Ipv4Metric,
        })
    return out


def default_source_ip():
    """Source IP the OS would use for internet traffic (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 53))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()

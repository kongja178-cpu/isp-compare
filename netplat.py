"""OS-specific bits: interface discovery, gateway MAC, Wi-Fi info, and binding
a socket to one link. Everything else in the app is plain Python sockets.

  windows  iphlpapi (iphlp.py) + netsh. Binding to the source IP is enough
           (strong-host model).
  mac      ifconfig / netstat / scutil / arp / system_profiler. Binding to the IP
           is NOT enough on macOS (weak host), so sockets also get IP_BOUND_IF.
  android  Termux. Android routes by network, not by source IP, and pinning a
           socket to an interface needs root, so only the active (default)
           network can be tested -- one link per run. Wi-Fi / cell info comes
           from Termux:API when installed.
  linux    ip(8). Same single-link limitation as Android without root.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading

if sys.platform == "win32":
    PLATFORM = "windows"
elif sys.platform == "darwin":
    PLATFORM = "mac"
elif "ANDROID_ROOT" in os.environ or "com.termux" in os.environ.get("PREFIX", ""):
    PLATFORM = "android"
else:
    PLATFORM = "linux"

# Several links tested side by side in one run (each socket pinned to its link)
MULTI_LINK = PLATFORM in ("windows", "mac")
IP_BOUND_IF = 25            # macOS <netinet/in.h>
WIFI_SAMPLE_EVERY = 5 if PLATFORM == "windows" else 10   # mac/android Wi-Fi queries are slower

if PLATFORM == "windows":
    import iphlp


def _run(cmd, timeout=8):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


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


# ---------------------------------------------------------------- binding

_ifindex = {}               # src ip -> interface index (mac)
_ifindex_lock = threading.Lock()


def _index_for(src_ip):
    with _ifindex_lock:
        if src_ip not in _ifindex:
            name = next((a["alias"] for a in adapters() if a["ip"] == src_ip), None)
            _ifindex[src_ip] = socket.if_nametoindex(name) if name else None
        return _ifindex[src_ip]


def bind(sock, src_ip):
    """Send this socket's traffic out the link that owns src_ip."""
    if not src_ip:
        return sock
    if PLATFORM == "mac":
        idx = _index_for(src_ip)
        if idx:
            sock.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF, idx)
    sock.bind((src_ip, 0))
    return sock


def check_links(src_ips):
    """Problems that would make a run measure the wrong link (empty list = fine)."""
    src_ips = [s for s in src_ips if s]
    if MULTI_LINK or not src_ips:
        return []
    default = default_source_ip()
    if len(src_ips) > 1:
        return [f"on {PLATFORM} only one link can be tested per run (the active network); "
                f"switch Wi-Fi / mobile data and run again with another label"]
    if src_ips[0] != default:
        return [f"{src_ips[0]} is not the active network ({default}); on {PLATFORM} only the "
                f"active network can be tested - switch to it, or use OS default route"]
    return []


# ---------------------------------------------------------------- interfaces

def adapters():
    """Up IPv4 interfaces: alias, desc, ip, prefix, gateway, mac, media, link_speed, dns, metric."""
    return {"windows": _adapters_windows, "mac": _adapters_mac}.get(PLATFORM, _adapters_linux)()


def _media_windows(if_type, desc):
    d = desc.lower()
    if "remote ndis" in d or "apple mobile device" in d:
        return "USB tether"
    if "bluetooth" in d:
        return "Bluetooth tether"
    if if_type == iphlp.IF_TYPE_WIFI or "wi-fi" in d or "wireless" in d:
        return "Wi-Fi"
    if if_type == iphlp.IF_TYPE_ETHERNET:
        return "Ethernet"
    return "Unknown"


def _adapters_windows():
    out = []
    for d in iphlp.adapters():
        d = dict(d, media=_media_windows(d.pop("if_type"), d["desc"]))
        out.append(d)
    return out


def _adapters_mac():
    ports = {}              # en0 -> "Wi-Fi", en5 -> "iPhone USB", ...
    port = None
    for line in _run(["networksetup", "-listallhardwareports"]).splitlines():
        if line.startswith("Hardware Port:"):
            port = line.split(":", 1)[1].strip()
        elif line.startswith("Device:") and port:
            ports[line.split(":", 1)[1].strip()] = port
    gws, order = {}, []
    for line in _run(["netstat", "-rnf", "inet"]).splitlines():
        f = line.split()
        if len(f) >= 4 and f[0] == "default" and re.match(r"\d+\.\d+\.\d+\.\d+$", f[1]):
            gws.setdefault(f[3], f[1])
            order.append(f[3])
    dns = _mac_dns()
    out, cur = [], None
    for line in _run(["ifconfig"]).splitlines():
        if line and not line[0].isspace():
            cur = {"alias": line.split(":", 1)[0], "up": "<UP" in line or ",UP" in line}
            out.append(cur)
        elif cur is not None:
            t = line.strip()
            if t.startswith("inet ") and "ip" not in cur:
                f = t.split()
                cur["ip"] = f[1]
                if "netmask" in f:
                    cur["prefix"] = bin(int(f[f.index("netmask") + 1], 16)).count("1")
            elif t.startswith("ether "):
                cur["mac"] = t.split()[1]
            elif t.startswith("media:"):
                m = re.search(r"\((\S+)", t)
                cur["link_speed"] = m.group(1) if m else None
            elif t.startswith("status:"):
                cur["active"] = t.endswith("active")
    res = []
    for a in out:
        if not a.get("up") or not a.get("ip") or a["ip"].startswith("127.") or a.get("active") is False:
            continue
        port = ports.get(a["alias"], "")
        p = port.lower()
        media = ("Wi-Fi" if "wi-fi" in p or "airport" in p else
                 "USB tether" if "iphone" in p or "rndis" in p or "android" in p else
                 "Bluetooth tether" if "bluetooth" in p else
                 "Ethernet" if "ethernet" in p or "lan" in p or "thunderbolt" in p else
                 "VPN" if a["alias"].startswith(("utun", "ppp", "ipsec")) else port or "Unknown")
        res.append({"alias": a["alias"], "desc": port, "ip": a["ip"], "prefix": a.get("prefix"),
                    "gateway": gws.get(a["alias"]), "mac": a.get("mac"), "media": media,
                    "link_speed": a.get("link_speed") if media == "Ethernet" else None,
                    "dns": dns.get(a["alias"], dns.get("*", [])),
                    "metric": order.index(a["alias"]) if a["alias"] in order else 99})
    return res


def _mac_dns():
    """scutil --dns -> {ifname: [servers]}; '*' = resolvers not tied to an interface."""
    out, servers, ifname = {}, [], None

    def flush():
        if servers:
            out.setdefault(ifname or "*", [])
            out[ifname or "*"] += [s for s in servers if s not in out[ifname or "*"]]

    for line in _run(["scutil", "--dns"]).splitlines():
        t = line.strip()
        if t.startswith("resolver #") or t.startswith("DNS configuration (for scoped"):
            flush()
            servers, ifname = [], None
        elif t.startswith("nameserver[") and re.search(r":\s*(\d+\.\d+\.\d+\.\d+)$", t):
            servers.append(t.rsplit(":", 1)[1].strip())
        elif t.startswith("if_index"):
            m = re.search(r"\((\w+)\)", t)
            ifname = m.group(1) if m else None
    flush()
    return out


def _adapters_linux():
    res = []
    try:
        addrs = json.loads(_run(["ip", "-j", "-4", "addr", "show"]) or "[]")
        routes = json.loads(_run(["ip", "-j", "-4", "route", "show", "default"]) or "[]")
    except ValueError:
        addrs, routes = [], []
    gws = {}
    for r in routes:
        gws.setdefault(r.get("dev"), (r.get("gateway"), r.get("metric", 0)))
    for a in addrs:
        name = a.get("ifname")
        inet = next((x for x in a.get("addr_info", []) if x.get("family") == "inet"), None)
        if not inet or name == "lo" or "UP" not in a.get("flags", []):
            continue
        gw, metric = gws.get(name, (None, 99))
        res.append({"alias": name, "desc": "", "ip": inet["local"], "prefix": inet.get("prefixlen"),
                    "gateway": gw, "mac": a.get("address"), "media": _media_linux(name),
                    "link_speed": None, "dns": [], "metric": metric})
    if res:
        return res
    # Android 10+ blocks netlink for apps: fall back to the active network only
    ip = default_source_ip()
    if not ip:
        return []
    gw = None
    m = re.search(r"via (\S+) dev (\S+)", _run(["ip", "route", "get", "8.8.8.8"]))
    w = _termux("termux-wifi-connectioninfo") or {}
    on_wifi = w.get("ip") == ip
    name = m.group(2) if m else ("wlan0" if on_wifi else "mobile")
    if m:
        gw = m.group(1)
    return [{"alias": name, "desc": "", "ip": ip, "prefix": None, "gateway": gw, "mac": None,
             "media": "Wi-Fi" if on_wifi else _media_linux(name), "link_speed": None, "dns": [],
             "metric": 0}]


def _media_linux(name):
    if name.startswith(("wlan", "wl")):
        return "Wi-Fi"
    if name.startswith(("rmnet", "ccmni", "wwan", "mobile", "seth", "pdp")):
        return "Mobile data"
    if name.startswith(("usb", "rndis")):
        return "USB tether"
    if name.startswith(("eth", "en")):
        return "Ethernet"
    if name.startswith(("tun", "wg", "ppp")):
        return "VPN"
    return "Unknown"


def gateway_mac(gw, src):
    if not gw:
        return None
    if PLATFORM == "windows":
        return iphlp.gateway_mac(gw, src)
    if PLATFORM == "mac":
        m = re.search(r" at ([0-9a-f:]+) ", _run(["arp", "-n", gw]))
        # macOS drops leading zeros (0:1a:...) -> normalise
        return ":".join(f"{int(x, 16):02x}" for x in m.group(1).split(":")) if m else None
    m = re.search(r"lladdr ([0-9a-f:]+)", _run(["ip", "neigh", "show", gw]))
    return m.group(1) if m else None


# ---------------------------------------------------------------- Wi-Fi / cell

def wifi_status():
    """{interface alias: {ssid, bssid, band, channel, radio, rssi_dbm, signal_pct, rx_mbps, tx_mbps}}"""
    return {"windows": _wifi_windows, "mac": _wifi_mac,
            "android": _wifi_android}.get(PLATFORM, lambda: {})()


def _wifi_windows():
    out = _run(["netsh", "wlan", "show", "interfaces"], timeout=10)
    keys = {"name": "name", "state": "state", "ssid": "ssid", "ap bssid": "bssid",
            "bssid": "bssid", "band": "band", "channel": "channel", "radio type": "radio",
            "authentication": "auth", "receive rate (mbps)": "rx_mbps",
            "transmit rate (mbps)": "tx_mbps", "signal": "signal_pct", "rssi": "rssi_dbm"}
    result, cur = {}, None
    for line in out.splitlines():
        if ":" not in line:
            continue
        k, v = (x.strip() for x in line.split(":", 1))
        k = keys.get(k.lower())
        if not k:
            continue
        if k == "name":
            cur = result.setdefault(v, {})
            continue
        if cur is None:
            continue
        if k in ("signal_pct", "rssi_dbm", "channel"):
            try:
                v = int(v.rstrip("%"))
            except ValueError:
                pass
        elif k in ("rx_mbps", "tx_mbps"):
            try:
                v = float(v)
            except ValueError:
                pass
        cur[k] = v
    for w in result.values():
        # older Windows builds don't print Rssi; estimate from signal quality
        if "rssi_dbm" not in w and isinstance(w.get("signal_pct"), int):
            w["rssi_dbm"] = w["signal_pct"] // 2 - 100
            w["rssi_estimated"] = True
    return result


def _pct(rssi):
    return max(0, min(100, 2 * (rssi + 100))) if isinstance(rssi, int) else None


def _wifi_mac():
    """system_profiler (no sudo). macOS 14+ hides SSID/BSSID unless the terminal
    app has Location Services permission -- then they show as None."""
    try:
        data = json.loads(_run(["system_profiler", "SPAirPortDataType", "-json"], timeout=15) or "{}")
    except ValueError:
        return {}
    res = {}
    for ctl in data.get("SPAirPortDataType", []):
        for itf in ctl.get("spairport_airport_interfaces", []):
            cur = itf.get("spairport_current_network_information")
            if not cur:
                continue
            m = re.match(r"(-?\d+) dBm", cur.get("spairport_signal_noise", ""))
            rssi = int(m.group(1)) if m else None
            ch = str(cur.get("spairport_network_channel", ""))
            chm = re.match(r"(\d+)", ch)
            band = "5 GHz" if "5GHz" in ch else "6 GHz" if "6GHz" in ch else "2.4 GHz" if "2GHz" in ch else None
            ssid = cur.get("_name")
            res[itf.get("_name")] = {
                "ssid": None if ssid in (None, "<redacted>") else ssid,
                "bssid": cur.get("spairport_network_bssid"),
                "band": band, "channel": int(chm.group(1)) if chm else None,
                "radio": cur.get("spairport_network_phymode"),
                "rssi_dbm": rssi, "signal_pct": _pct(rssi),
                "tx_mbps": cur.get("spairport_network_rate"), "rx_mbps": None,
            }
    return res


def _termux(cmd, timeout=8):
    if not shutil.which(cmd):
        return None
    try:
        return json.loads(_run([cmd], timeout=timeout) or "null")
    except ValueError:
        return None


def _wifi_android():
    """Termux:API (pkg install termux-api + the Termux:API app). BSSID/SSID need the
    Location permission for Termux:API."""
    w = _termux("termux-wifi-connectioninfo")
    if not w or w.get("supplicant_state") != "COMPLETED":
        return {}
    freq = w.get("frequency_mhz") or 0
    ssid = (w.get("ssid") or "").strip('"')
    rssi = w.get("rssi")
    info = {"ssid": None if ssid in ("", "<unknown ssid>") else ssid,
            "bssid": None if w.get("bssid") in (None, "02:00:00:00:00:00") else w.get("bssid"),
            "band": "5 GHz" if 4900 <= freq < 5900 else "6 GHz" if freq >= 5925 else "2.4 GHz" if freq else None,
            "channel": (freq - 5000) // 5 if 4900 <= freq < 5900 else (freq - 2407) // 5 if 2400 <= freq < 2500 else None,
            "radio": None, "rssi_dbm": rssi, "signal_pct": _pct(rssi),
            "rx_mbps": w.get("link_speed_mbps"), "tx_mbps": None}
    names = [a["alias"] for a in adapters() if a["media"] == "Wi-Fi"] or ["wlan0"]
    return {n: info for n in names}


def cell_status():
    """Android mobile data: operator, network type, signal (Termux:API)."""
    if PLATFORM != "android":
        return None
    d = _termux("termux-telephony-deviceinfo") or {}
    if not d:
        return None
    out = {"operator": d.get("network_operator_name"), "network_type": d.get("data_network_type")
           or d.get("network_type"), "data_state": d.get("data_state")}
    cells = _termux("termux-telephony-cellinfo") or []
    reg = next((c for c in cells if c.get("registered")), None)
    if reg:
        out.update(cell_type=reg.get("type"), rsrp_dbm=reg.get("rsrp"), rsrq_db=reg.get("rsrq"),
                   dbm=reg.get("dbm"), level=reg.get("level"))
    return out


def capabilities():
    try:
        import playwright  # noqa: F401
        page = True
    except ImportError:
        page = False
    return {"platform": PLATFORM, "multi_link": MULTI_LINK, "page_load": page,
            "termux_api": bool(shutil.which("termux-wifi-connectioninfo")) if PLATFORM == "android" else None}

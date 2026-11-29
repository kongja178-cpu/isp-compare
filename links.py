"""Link (uplink/ISP) discovery.

A "link" is a label plus an optional source IP. When src_ip is set, every probe
is pinned to that interface (netplat.bind) so traffic leaves through it. When src_ip is None the OS default route is used -- that's the
"sequential" mode where you test one ISP at a time and tag the run.
"""
import json
import threading
import time

import netplat
from probes.http_probe import fetch_text

def wifi_status():
    return netplat.wifi_status()


def list_interfaces():
    """IPv4 interfaces that have a default gateway (i.e. can reach the internet)."""
    wifi = netplat.wifi_status()
    default = netplat.default_source_ip()
    result = []
    for d in sorted(netplat.adapters(), key=lambda a: a["metric"]):
        if d["ip"].startswith("169.254."):
            continue
        # Android often can't see the gateway (netlink blocked): keep the active network
        if not d["gateway"] and d["ip"] != default:
            continue
        info = {k: d.get(k) for k in ("alias", "desc", "ip", "prefix", "gateway", "mac", "media",
                                      "link_speed", "dns")}
        info["gateway_mac"] = netplat.gateway_mac(d["gateway"], d["ip"])
        info["wifi"] = wifi.get(d["alias"])
        if d["media"] == "Mobile data":
            info["cell"] = netplat.cell_status()
        result.append(info)
    return result


def interface_for(src_ip):
    if not src_ip:
        return None
    return next((i for i in list_interfaces() if i["ip"] == src_ip), None)


def default_interface():
    """Interface currently holding the default route with the lowest metric."""
    ip = netplat.default_source_ip()
    return interface_for(ip) if ip else None


def public_info(src_ip=None):
    """Public IP + ISP/ASN as seen from the internet through this link."""
    for url in ("https://ipinfo.io/json", "https://ifconfig.co/json"):
        try:
            body = json.loads(fetch_text(url, src_ip=src_ip, timeout=6))
            ip = body.get("ip")
            org = body.get("org") or " ".join(
                str(x) for x in (body.get("asn"), body.get("asn_org")) if x)
            return {"public_ip": ip, "isp": org}
        except Exception as e:  # try next provider
            err = str(e)
    return {"public_ip": None, "isp": None, "error": err}


class WifiSampler:
    """Samples RSSI/rate of a Wi-Fi interface every few seconds during a run,
    so a signal dip while users were testing shows up next to the results."""

    def __init__(self, alias, every=netplat.WIFI_SAMPLE_EVERY):
        self.alias, self.every = alias, every
        self.samples = []
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while True:
            w = wifi_status().get(self.alias)
            if w:
                self.samples.append({"t": time.strftime("%H:%M:%S"),
                                     **{k: w.get(k) for k in ("rssi_dbm", "signal_pct", "rx_mbps",
                                                              "tx_mbps", "bssid", "channel")}})
            if self._stop.wait(self.every):
                return

    def start(self):
        self._t.start()
        return self

    def stop(self):
        self._stop.set()
        self._t.join(timeout=15)
        rssi = [s["rssi_dbm"] for s in self.samples if isinstance(s.get("rssi_dbm"), int)]
        return {"samples": self.samples,
                "rssi_min": min(rssi) if rssi else None,
                "rssi_max": max(rssi) if rssi else None,
                "rssi_avg": round(sum(rssi) / len(rssi), 1) if rssi else None,
                "bssids": list(dict.fromkeys(s["bssid"] for s in self.samples if s.get("bssid"))),
                "roamed": len({s.get("bssid") for s in self.samples}) > 1}

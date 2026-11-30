# ISP Compare

Local web tool to compare how apps perform over different uplinks (e.g. office
ISP vs phone tethering) — side by side in one run, with hop-by-hop paths, and
every run saved for later comparison.

Runs on **Windows, macOS and Android (Termux)**, plus Linux. No admin/root needed.

![ISP Compare](docs/screenshot.png)

## Download (Windows)
**Easy download:** see the [`download/`](download/) folder for direct links and checksums.
Quick link: [download folder](download/README.md) · [latest release](../../releases/latest)

The `.exe` is **Windows-only** (Windows 10/11, 64-bit). It does not run on macOS, Linux or Android; there, run from source (see below).
Get the **installer** (`ISP-Compare-Setup-<version>.exe`) or the **portable** exe (`ISP-Compare-<version>-portable.exe`) plus `SHA256SUMS.txt` from the [download page](download/README.md) or the [latest Release](../../releases/latest). No Python needed.
Verify before running: `certutil -hashfile <file> SHA256` must match `SHA256SUMS.txt`.
The exe is **not code-signed**, so SmartScreen may warn: *More info -> Run anyway*.
Results are saved locally in `%LOCALAPPDATA%\ISP Compare\`; nothing is uploaded.
This repository is published **read-only**: source is for reading and auditing; issues and pull requests are not accepted. Security reports: see `SECURITY.md`.

## One-click app (for users)

**Windows:** give users `dist/ISP Compare.exe` (one file, ~56 MB, no Python needed). When they
double-click it, a console window opens ("ISP Compare is running...") and the dashboard opens in
the browser after ~10 s. Closing the window, or clicking **Quit** in the dashboard, stops it.
Double-clicking again while it runs just reopens the dashboard. Results are saved in
`%LOCALAPPDATA%\ISP Compare\`. The exe isn't code-signed, so SmartScreen may say
"Windows protected your PC": click **More info → Run anyway** (or have IT allow-list it).

**macOS:** build it on a Mac (PyInstaller can't build a Mac app on Windows):

```
pip3 install -r requirements.txt -r requirements-browser.txt pyinstaller
python3 build.py        # -> dist/ISP Compare.app
```

Zip `ISP Compare.app` and send it. Users double-click it and the dashboard opens; there's no
window, so they stop it with **Quit**. The app is unsigned: the first time, right-click → **Open**
→ Open (or run `xattr -dr com.apple.quarantine "ISP Compare.app"`). Data is saved in
`~/Library/Application Support/ISP Compare/`.

**Portable vs installer (Windows):** the portable exe keeps results in `data\` beside it. The installer
adds a Start Menu entry and uninstaller (per-user, no admin) and keeps results in `%LOCALAPPDATA%\ISP Compare\`.
Build: `python build.py` then `ISCC installer\isp-compare.iss` (installer); `python build.py --portable` (portable).

Rebuild the Windows exe after code changes with `python build.py` (same pip line, on Windows).
Page loads use the user's installed Chrome or Edge. Analyze with Claude needs the `claude` CLI,
so it only works on an engineer's machine.

## Run from source

**Windows / macOS**

```
pip install -r requirements.txt -r requirements-browser.txt   # macOS: pip3 / python3
python app.py          # opens http://127.0.0.1:8088
```

The page-load check uses the installed Google Chrome (falls back to Edge). Leave out
`requirements-browser.txt` to skip it.

**Android (Termux)**. Install **Termux** and **Termux:API** from F-Droid (the Play Store
Termux is outdated). Then, in Termux:

```
pkg update && pkg install python rust binutils termux-api
export ANDROID_API_LEVEL=$(getprop ro.build.version.sdk)   # needed to build pydantic-core
pip install -r requirements.txt                            # first time: ~10-20 min (compiles)
python app.py
```

Open http://127.0.0.1:8088 in the phone's browser. To get the code onto the phone, run
`termux-setup-storage` and copy the `isp-compare` folder from Downloads, or `git clone` it.
Give the Termux:API app the Location permission, or Android hides the SSID and BSSID.

**Check a new machine** with `python doctor.py`. It prints what was detected and tries
ping, MTR, DNS and HTTPS once. Send the output if something fails.

**Tests** (no network needed): `pip install -r requirements-dev.txt`, then
`python -m unittest discover -s tests`.

### What differs per OS

| | Windows | macOS | Android (Termux) |
|---|---|---|---|
| Links side by side in one run | yes | yes (`IP_BOUND_IF`) | **no**: only the active network, one link per run |
| Ping / MTR | IcmpSendEcho2Ex | unprivileged ICMP socket | unprivileged ICMP socket |
| Interface, gateway, gateway MAC | iphlpapi | ifconfig / netstat / arp | best effort (Android blocks most of it) |
| Wi-Fi SSID / BSSID / RSSI | netsh | system_profiler (SSID/BSSID may be hidden on macOS 14+) | Termux:API |
| Mobile operator / type / RSRP | – | – | Termux:API |
| HTTP, DNS, TCP ping, speed test | yes | yes | yes |
| Page load (real browser), login | yes | yes | no |

On Android, compare Wi-Fi with mobile data like this: run with Wi-Fi on, turn Wi-Fi off,
run again with another label, then use **Runs → Compare selected links**.
Analyze with Claude needs the `claude` CLI and doesn't work on the phone. You can analyse
the phone's runs on a laptop by copying `data/results.db`.

Data is stored in `data/results.db` (SQLite).

## Testing two ISPs at once

Connect both links at the same time — e.g. office Wi-Fi **and** phone via USB
tethering (or office Ethernet + phone hotspot on Wi-Fi). Both appear under
**Links**; tick both and start. Every probe binds to that interface's IP, so
its traffic leaves through that link (Windows / macOS; on Android test one link per run).

Check the **Links** card after the run: the public IP / ISP must differ per
link, and hop 1 in the path view must be each link's own gateway.

Only one link available? Use **OS default route** with a label, run, switch
link, run again with another label, then tick both in **Runs → Compare
selected links**.

## What is measured

| Per link | Per target (per link) |
|---|---|
| Interface, media (Wi-Fi / Ethernet / USB tether), MAC, link speed | HTTP: DNS, TCP, TLS, TTFB, total, status, bytes, cert issuer (shows SSL inspection) |
| Gateway IP + MAC, gateway ping (avg/loss/jitter) | DNS: link DNS vs 8.8.8.8 vs 1.1.1.1 — time + answers (CDN mapping) |
| Public IP + ISP/ASN | ICMP ping: loss, avg, jitter |
| Wi-Fi: SSID, BSSID, band, channel, radio, RSSI, PHY rates | TCP connect ping (where ICMP is blocked) |
| Wi-Fi sampled every 5 s during run: RSSI min/avg/max, BSSIDs seen, roaming | MTR hop-by-hop: IP, rDNS, ASN, loss, avg/best/worst, jitter, flags |

Reading it: gateway ping bad → local (Wi-Fi/LAN). Gateway fine but targets
slow / latency jump at a hop with an ISP ASN → upstream. TLS cert issuer
showing the firewall vendor on one link only → SSL inspection on that path.

## Page load (real browser)

The **Page load** check opens each URL in headless Chrome (your installed Chrome,
falls back to Edge) with a cold cache, the way a user browses, and measures:
server response, first paint, **content visible (LCP)**, DOM ready, load event and
**fully loaded** (network idle), plus requests, MB, domains, failed requests
(e.g. blocked by a firewall) and the slowest resources. Each link gets its own local
SOCKS5 relay (`probes/socks_relay.py`) bound to that link's IP and DNS, so the whole
page — every script, image and API call — goes through that ISP. QUIC/UDP isn't
relayed, so Chrome uses TCP. Page loads run after the other checks, one target at a
time per link. "Faster" on Compare is judged on content visible (LCP).

### Logged-in pages

Page loads start logged out, so an app behind SSO measures its login screen. To measure
the real app, go to **Run → Log in…**, give the session a name and the app's start URL,
then click **Open Chrome**. A normal Chrome window opens, and you log in as usual
(SSO, MFA). Click **Done** or just close the window. The cookies are saved in
`data/sessions/<name>.json` (`probes/login_session.py`). Pick the session under
"Page load login session" before you start a run. Every page load still starts with a
cold cache; only the login is reused. A page that still lands on a login/SSO URL is
flagged "ended on a login page". The session files hold live login cookies: they never
leave the laptop, and you should delete them (Delete button) when you're done. Logging
in again under the same name adds or refreshes cookies, so one session can cover several apps.

## Speed test (per link)

The **Speed test** check (`probes/speedtest.py`) measures each link's download and upload
against Cloudflare's speed endpoints (`speed.cloudflare.com/__down` / `__up`, the same ones
speed.cloudflare.com uses), bound to the link's IP: 4 parallel streams, 10 s per direction
(setting "Speed test s"), measured after a warm-up. It also measures HTTP latency idle and
**during** download/upload. A rise of more than ~100 ms means bufferbloat: the link feels slow
under load even when Mbps look fine. It records the Cloudflare PoP reached (CGK = Jakarta,
SIN = Singapore) and the egress IP. Speed tests run last and one link at a time, so they can't
skew the latency checks. Data is capped at 200 MB per direction per link (`speed_max_mb`),
which matters on metered tethering. Results appear in the **Speed test** card on Compare,
in CSV columns `speed_*`, and in the MCP/Analyze summary.

## Live MTR

**Live MTR** tab: continuous mtr (like WinMTR) to one or more targets (one per line, max 20) over one or more
links at once — Loss%, Snt, Last, Avg, Best, Wrst, StDev, jitter, rDNS + ASN per
hop, refreshed every second, auto-stop after N minutes. **Save as run** stores it
as a normal run (check `mtr`) so it can be compared with other runs/links and
read through the MCP server. The batch test's "MTR" check is the same engine
with a fixed number of cycles.

## Claude integration

- **Analyze with Claude** (top of the Compare page) sends a compact summary of the
  links shown to the local Claude Code CLI (`claude -p`, your existing login, no
  tools/MCP, no saved session). It returns a verdict, the evidence and next steps
  in ~20–60 s. Results are saved per set of links, and older analyses are in the dropdown.
- **MCP server** `mcp_server.py` (read-only, reads `data/results.db` directly so
  the dashboard doesn't need to be running). Install its dependency and register it once:

  ```
  pip install -r requirements-mcp.txt
  claude mcp add -s user isp-compare -- python "<path>\mcp_server.py"
  ```
  When you use the .exe, results are not in `data\`: set `ISP_COMPARE_DATA` to the exe's data
  folder (`%LOCALAPPDATA%\ISP Compare`, or `data` next to the portable exe), e.g.
  `claude mcp add -s user isp-compare -e ISP_COMPARE_DATA="%LOCALAPPDATA%\ISP Compare" -- python "<path>\mcp_server.py"`.

  Tools: `list_runs`, `get_run`, `compare_links`, `get_target_detail`,
  `get_trend`, `list_targets`, `get_saved_analyses`. Then just ask Claude Code,
  e.g. "compare the last office and tether runs in isp-compare".

## Files

- `app.py` — FastAPI API + dashboard
- `runner.py` — runs targets × links × checks
- `links.py` — interface, Wi-Fi, gateway, public IP discovery
- `netplat.py` — per-OS layer: interfaces, gateway MAC, Wi-Fi/mobile info, pinning sockets to a link
- `iphlp.py` — Windows adapter enumeration (GetAdaptersAddresses, SendARP) via ctypes
- `doctor.py` — self-check for a new machine
- `build.py` — builds the one-click app (`dist/`); `paths.py` — data folder (source: `./data`, app: per-user app-data)
- `probes/` — `http_probe`, `dns_probe`, `icmp` (IcmpSendEcho2Ex on Windows, ICMP datagram sockets elsewhere), `tcp_ping`, `mtr`
- `db.py` — SQLite storage
- `summary.py` — comparison/compact summaries + analysis prompt (shared by UI, MCP, analyzer)
- `mcp_server.py` — read-only MCP server for Claude Code
- `static/` — dashboard UI

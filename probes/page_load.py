"""Real browser page load: what a user actually waits for.

Opens the URL in headless Chrome (installed Chrome via Playwright, cold cache:
new browser context per attempt) through a per-link SOCKS relay, and measures:
TTFB, first paint (FCP), largest paint (LCP), DOMContentLoaded, load event and
"fully loaded" (network idle), plus every request: count, bytes, domains,
failures (e.g. blocked by a firewall) and the slowest resources.
"""
import re
import statistics
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from probes.socks_relay import SocksRelay

LOAD_TIMEOUT_MS = 45000
IDLE_TIMEOUT_MS = 15000

_JS_METRICS = """async () => {
  const nav = performance.getEntriesByType('navigation')[0] || {};
  const fcp = (performance.getEntriesByName('first-contentful-paint')[0] || {}).startTime;
  const lcp = await new Promise(res => {
    let v = null;
    try {
      new PerformanceObserver(l => { for (const e of l.getEntries()) v = e.startTime; })
        .observe({type: 'largest-contentful-paint', buffered: true});
    } catch (e) {}
    setTimeout(() => res(v), 300);
  });
  const res = performance.getEntriesByType('resource')
    .map(r => ({url: r.name, ms: r.duration, type: r.initiatorType}))
    .sort((a, b) => b.ms - a.ms).slice(0, 5);
  return {ttfb: nav.responseStart, dcl: nav.domContentLoadedEventEnd, load: nav.loadEventEnd,
          fcp, lcp, slowest: res};
}"""


_LOGIN_URL = re.compile(r"login|signin|sign-in|sso|saml|oauth|authorize|/auth", re.I)


def _one(browser, url, storage_state=None):
    ctx = browser.new_context(ignore_https_errors=False, viewport={"width": 1366, "height": 768},
                              storage_state=storage_state)
    page = ctx.new_page()
    reqs = {"count": 0, "bytes": 0, "failed": [], "aborted": 0, "domains": set(), "status": None}

    def finished(r):
        reqs["count"] += 1
        reqs["domains"].add(urlsplit(r.url).hostname)
        try:
            s = r.sizes()
            reqs["bytes"] += s.get("responseBodySize", 0) + s.get("responseHeadersSize", 0)
        except Exception:
            pass

    def failed(r):
        reqs["count"] += 1
        reqs["domains"].add(urlsplit(r.url).hostname)
        err = r.failure or "failed"
        if "ERR_ABORTED" in err:             # cancelled by the page itself (normal), not a network failure
            reqs["aborted"] += 1
        else:
            reqs["failed"].append({"url": r.url[:200], "error": err})

    page.on("requestfinished", finished)
    page.on("requestfailed", failed)
    out = {"ok": False, "error": None, "load_timeout": False}
    t0 = time.perf_counter()
    try:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=LOAD_TIMEOUT_MS)
        reqs["status"] = resp.status if resp else None
        left = max(1000, LOAD_TIMEOUT_MS - int((time.perf_counter() - t0) * 1000))
        try:
            page.wait_for_load_state("load", timeout=left)
        except Exception:
            out["load_timeout"] = True       # e.g. ad-heavy pages that never finish: keep paint metrics
        out["load_wall_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        out["idle_reached"] = False
        if not out["load_timeout"]:
            try:
                page.wait_for_load_state("networkidle", timeout=IDLE_TIMEOUT_MS)
                out["idle_reached"] = True
            except Exception:
                pass                         # page keeps polling (chat/analytics): cap at timeout
        # network idle fires 500 ms after the last request finished
        out["fully_loaded_ms"] = round((time.perf_counter() - t0) * 1000 - (500 if out["idle_reached"] else 0), 1)
        m = page.evaluate(_JS_METRICS)
        # ended on a login/SSO page = measured the login screen, not the app
        out["login_page"] = bool(_LOGIN_URL.search(page.url)) and not _LOGIN_URL.search(url)
        out.update(ok=True, final_url=page.url, title=page.title()[:120],
                   ttfb_ms=_r(m["ttfb"]), fcp_ms=_r(m["fcp"]), lcp_ms=_r(m["lcp"]),
                   dcl_ms=_r(m["dcl"]), load_ms=_r(m["load"]), slowest=[
                       {"url": s["url"][:200], "ms": _r(s["ms"]), "type": s["type"]} for s in m["slowest"]])
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {str(e).splitlines()[0][:300]}"
        out["load_wall_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    finally:
        out.update(status=reqs["status"], requests=reqs["count"], bytes=reqs["bytes"],
                   domains=len(reqs["domains"]), failed_count=len(reqs["failed"]),
                   aborted=reqs["aborted"], failed=reqs["failed"][:15])
        ctx.close()
    return out


def _r(v):
    return round(v, 1) if isinstance(v, (int, float)) and v > 0 else None


class PageLoader:
    """One headless Chrome per link, all traffic through that link's relay."""

    def __init__(self, src_ip=None, dns=None, storage_state=None):
        self.storage_state = storage_state
        self.session_name = None
        self.relay = SocksRelay(src_ip, dns)
        self.pw = sync_playwright().start()
        try:
            self.browser = self.pw.chromium.launch(
                channel="chrome", headless=True, proxy={"server": self.relay.url},
                args=["--disable-quic", "--no-first-run", "--disable-extensions"])
        except Exception:
            self.browser = self.pw.chromium.launch(   # fall back to Edge
                channel="msedge", headless=True, proxy={"server": self.relay.url},
                args=["--disable-quic", "--no-first-run", "--disable-extensions"])

    def probe(self, url, repeats=2):
        samples = [_one(self.browser, url, self.storage_state) for _ in range(repeats)]
        ok = [s for s in samples if s["ok"]]
        res = {"url": url, "attempts": repeats, "success": len(ok), "samples": samples,
               "error": None if ok else samples[-1]["error"]}
        for k in ("ttfb_ms", "fcp_ms", "lcp_ms", "dcl_ms", "load_ms", "fully_loaded_ms", "load_wall_ms"):
            vals = [s[k] for s in ok if s.get(k) is not None]
            res[k] = round(statistics.median(vals), 1) if vals else None
        last = (ok or samples)[-1]
        for k in ("status", "requests", "bytes", "domains", "failed_count", "failed",
                  "final_url", "title", "slowest", "idle_reached", "load_timeout", "login_page"):
            res[k] = last.get(k)
        res["session"] = self.session_name
        return res

    def close(self):
        for f in (self.browser.close, self.pw.stop, self.relay.close):
            try:
                f()
            except Exception:
                pass

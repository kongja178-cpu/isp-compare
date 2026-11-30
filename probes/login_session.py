"""Saved browser logins for the page-load check.

The user logs in once in a visible Chrome window (SSO / MFA work as normal);
cookies + localStorage are saved as a Playwright storage state in
data/sessions/<name>.json. Page loads can then start from that state, so a
logged-in page (e.g. the Workday home page) is measured instead of the login
redirect. Each page load still gets a fresh context, so the HTTP cache stays cold.

The files hold live session cookies: they stay on this laptop, delete them when done.
"""
import json
import re
import threading
import time

import paths

DIR = paths.data_dir() / "sessions"
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
MAX_LOGIN_S = 15 * 60

_state = {"name": None, "url": None, "status": "idle", "error": None, "done": False}
_lock = threading.Lock()


def path(name):
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise ValueError("session name: letters, digits, - and _ only (max 40)")
    return DIR / f"{name}.json"


def list_sessions():
    out = []
    for p in sorted(DIR.glob("*.json")):
        try:
            st = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        cookies = st.get("cookies", [])
        exp = [c["expires"] for c in cookies if c.get("expires", -1) > 0]
        out.append({"name": p.stem, "saved_at": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)),
                    "cookies": len(cookies),
                    "domains": sorted({c["domain"].lstrip(".") for c in cookies})[:20],
                    "earliest_expiry": time.strftime("%Y-%m-%d %H:%M", time.localtime(min(exp))) if exp else None})
    return out


def delete(name):
    p = path(name)
    if p.exists():
        p.unlink()


def status():
    return dict(_state)


def finish():
    """'Done' clicked in the dashboard: save and close the login window."""
    _state["done"] = True


def start_login(name, url):
    p = path(name)
    with _lock:
        if _state["status"] == "open":
            raise RuntimeError(f"a login window is already open ({_state['name']})")
        _state.update(name=name, url=url, status="open", error=None, done=False)
    threading.Thread(target=_login, args=(p, url), daemon=True).start()


def _login(p, url):
    saved = None
    try:
        from playwright.sync_api import sync_playwright  # inside try: a missing module must not leave status "open"
        with sync_playwright() as pw:
            args = ["--no-first-run"]
            try:
                browser = pw.chromium.launch(channel="chrome", headless=False, args=args)
            except Exception:
                browser = pw.chromium.launch(channel="msedge", headless=False, args=args)
            ctx = browser.new_context(storage_state=str(p) if p.exists() else None, no_viewport=True)
            try:
                ctx.new_page().goto(url, timeout=60000)
            except Exception:
                pass  # slow IdP / aborted SSO redirect: keep the window open, the user can still log in
            end = time.time() + MAX_LOGIN_S
            # Snapshot the state every second: the user may just close the window when done.
            while not _state["done"] and time.time() < end:
                try:
                    if not ctx.pages:
                        break
                    saved = ctx.storage_state()
                    ctx.pages[0].wait_for_timeout(1000)
                except Exception:
                    break       # window closed mid-call
            if _state["done"]:
                try:
                    saved = ctx.storage_state()
                except Exception:
                    pass
            try:
                browser.close()
            except Exception:
                pass
        if saved and saved.get("cookies"):
            DIR.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(saved), encoding="utf-8")
            _state["status"] = "saved"
        else:
            _state.update(status="error", error="nothing saved (no cookies) - window closed before the page loaded?")
    except Exception as e:
        _state.update(status="error", error=f"{type(e).__name__}: {str(e).splitlines()[0][:300]}")

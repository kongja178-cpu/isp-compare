"""API / validation tests. Run: python -m unittest discover -s tests
Needs requirements.txt (+ httpx for FastAPI's TestClient). Uses a temporary data folder;
no network access."""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_TMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # sqlite keeps the db open
os.environ["ISP_COMPARE_DATA"] = _TMP.name
os.environ.pop("ISP_COMPARE_PORT", None)

from fastapi.testclient import TestClient  # noqa: E402

import app  # noqa: E402
import db  # noqa: E402
import runner  # noqa: E402
from probes import http_probe, login_session  # noqa: E402

BASE = "http://127.0.0.1:8088"
ORIGIN = {"Origin": BASE}


def client():
    return TestClient(app.app, base_url=BASE)


class Guard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def test_foreign_host_rejected(self):
        r = client().get("/api/runs", headers={"Host": "evil.example:8088"})
        self.assertEqual(r.status_code, 403)

    def test_post_without_origin_rejected(self):
        r = client().post("/api/runs/1/cancel")
        self.assertEqual(r.status_code, 403)

    def test_post_from_other_site_rejected(self):
        for o in ("https://evil.example", "http://127.0.0.1:9999", "null"):
            r = client().post("/api/quit", headers={"Origin": o})
            self.assertEqual(r.status_code, 403, o)

    def test_referer_fallback_accepted(self):
        r = client().post("/api/runs/999/cancel", headers={"Referer": BASE + "/"})
        self.assertEqual(r.status_code, 200)

    def test_security_headers(self):
        r = client().get("/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["x-frame-options"], "DENY")
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        self.assertIn("frame-ancestors 'none'", r.headers["content-security-policy"])

    def test_no_api_docs(self):
        self.assertEqual(client().get("/docs").status_code, 404)


class Validation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def post_run(self, targets=("example.com",), settings=None):
        return client().post("/api/runs", headers=ORIGIN, json={
            "name": "t", "targets": list(targets), "links": [{"label": "L", "src_ip": None}],
            "settings": settings or {}})

    def test_bad_targets(self):
        for t in ("https://host:abc/", "https://host:99999/", "ftp://host/", "https:///x", "a b"):
            r = self.post_run([t])
            self.assertEqual(r.status_code, 400, t)

    def test_bad_settings(self):
        for s in ({"max_hops": 0}, {"http_repeats": ""}, {"ping_count": -1}, {"page_repeats": 2.5},
                  {"checks": []}, {"checks": ["nope"]}, {"workers_per_link": 0}, {"page_session": "a\n"}):
            r = self.post_run(settings=s)
            self.assertEqual(r.status_code, 400, s)

    def test_clean_settings_ok(self):
        s = runner.clean_settings({"max_hops": 20, "checks": ["http", "http", "dns"], "unknown": 1})
        self.assertEqual(s["max_hops"], 20)
        self.assertEqual(s["checks"], ["http", "dns"])
        self.assertNotIn("unknown", s)

    def test_check_target(self):
        self.assertEqual(http_probe.check_target("example.com"), "https://example.com/")
        self.assertEqual(http_probe.check_target("http://example.com:8080/x"), "http://example.com:8080/x")

    def test_session_name_newline(self):
        with self.assertRaises(ValueError):
            login_session.path("abc\n")

    def test_bad_series(self):
        for q in ("series=x", "series=1", "series=a:b", "series=1:"):
            self.assertEqual(client().get("/api/compare?" + q).status_code, 400, q)

    def test_export_unknown_run(self):
        self.assertEqual(client().get("/api/runs/424242/export.json").status_code, 404)

    def test_target_list_validation(self):
        r = client().post("/api/target-lists", headers=ORIGIN, json={"name": " ", "targets": ["a"]})
        self.assertEqual(r.status_code, 400)
        r = client().post("/api/target-lists", headers=ORIGIN, json={"name": "qa", "targets": [" a ", ""]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(client().get("/api/target-lists").json()["qa"], ["a"])

    def test_live_mtr_bad_interval(self):
        r = client().post("/api/mtr", headers=ORIGIN, json={
            "targets": ["example.com"], "links": [{"label": "L"}], "interval": 0})
        self.assertEqual(r.status_code, 400)


class RunLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def test_running_run_cannot_be_deleted(self):
        rid = db.create_run("r", "", dict(runner.DEFAULTS), ["https://example.com/"])
        runner.progress[rid] = {"total": 1, "done": 0, "active": set(), "log": [], "cancel": False, "link_errors": 0}
        try:
            r = client().delete(f"/api/runs/{rid}", headers=ORIGIN)
            self.assertEqual(r.status_code, 409)
            runner.progress[rid]["status"] = "done"
            r = client().delete(f"/api/runs/{rid}", headers=ORIGIN)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(client().get(f"/api/runs/{rid}").status_code, 404)
        finally:
            runner.progress.pop(rid, None)

    def test_live_save_only_once(self):
        app.live_mtr[999] = {"targets": ["https://example.com/"], "entries": [], "links": [], "created_at": db.now()}
        try:
            r1 = client().post("/api/mtr/999/save", headers=ORIGIN, json={"name": "x"})
            self.assertEqual(r1.status_code, 200)
            r2 = client().post("/api/mtr/999/save", headers=ORIGIN, json={"name": "x"})
            self.assertEqual(r2.status_code, 409)
        finally:
            app.live_mtr.pop(999, None)
            db.delete_run(r1.json()["run_id"])

    def test_unknown_live_session(self):
        self.assertEqual(client().get("/api/mtr/123456").status_code, 404)


class Csv(unittest.TestCase):
    def test_formula_cells_neutralised(self):
        self.assertEqual(app._cell("=HYPERLINK(1)"), "'=HYPERLINK(1)")
        self.assertEqual(app._cell("@SUM(1)"), "'@SUM(1)")
        self.assertEqual(app._cell("Let's Encrypt"), "Let's Encrypt")
        self.assertEqual(app._cell(-5), -5)


if __name__ == "__main__":
    unittest.main()

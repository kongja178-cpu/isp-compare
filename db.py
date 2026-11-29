"""SQLite storage. Probe results are stored as JSON blobs keyed by
(run, link, target, kind) so new metrics don't need schema changes."""
import json
import sqlite3
import threading
from datetime import datetime
import paths

DB_PATH = paths.data_dir() / "results.db"
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT, notes TEXT, created_at TEXT, finished_at TEXT,
    status TEXT, settings TEXT, targets TEXT
);
CREATE TABLE IF NOT EXISTS run_links (
    run_id INTEGER, label TEXT, src_ip TEXT, iface TEXT,
    public_ip TEXT, isp TEXT, info TEXT,
    PRIMARY KEY (run_id, label)
);
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER, link_label TEXT, target TEXT, kind TEXT,
    data TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_results_run ON results(run_id);
CREATE INDEX IF NOT EXISTS ix_results_target ON results(target, kind);
CREATE TABLE IF NOT EXISTS target_lists (name TEXT PRIMARY KEY, targets TEXT);
CREATE TABLE IF NOT EXISTS analyses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    series TEXT, created_at TEXT, status TEXT, text TEXT
);
"""


def now():
    return datetime.now().isoformat(timespec="seconds")


def conn():
    DB_PATH.parent.mkdir(exist_ok=True)
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init(mark_interrupted=True):
    with conn() as c:
        c.executescript(SCHEMA)
        if mark_interrupted:
            # runs still "running" at dashboard startup were interrupted by a restart
            c.execute("UPDATE runs SET status='interrupted' WHERE status='running'")
            c.execute("UPDATE analyses SET status='interrupted' WHERE status='running'")


def create_run(name, notes, settings, targets):
    with _lock, conn() as c:
        cur = c.execute(
            "INSERT INTO runs (name, notes, created_at, status, settings, targets) "
            "VALUES (?,?,?,?,?,?)",
            (name, notes, now(), "running", json.dumps(settings), json.dumps(targets)))
        return cur.lastrowid


def finish_run(run_id, status="done"):
    with _lock, conn() as c:
        c.execute("UPDATE runs SET status=?, finished_at=? WHERE id=?", (status, now(), run_id))


def save_link(run_id, link):
    with _lock, conn() as c:
        c.execute("INSERT OR REPLACE INTO run_links VALUES (?,?,?,?,?,?,?)",
                  (run_id, link["label"], link.get("src_ip"), link.get("iface"),
                   link.get("public_ip"), link.get("isp"), json.dumps(link.get("info") or {})))


def save_result(run_id, link_label, target, kind, data):
    with _lock, conn() as c:
        c.execute("INSERT INTO results (run_id, link_label, target, kind, data, created_at) "
                  "VALUES (?,?,?,?,?,?)",
                  (run_id, link_label, target, kind, json.dumps(data), now()))


def list_runs():
    with conn() as c:
        runs = [dict(r) for r in c.execute("SELECT * FROM runs ORDER BY id DESC")]
        links = [dict(r) for r in c.execute("SELECT * FROM run_links")]
    for l in links:
        l["info"] = json.loads(l["info"] or "{}")
    for r in runs:
        r["settings"] = json.loads(r["settings"] or "{}")
        r["targets"] = json.loads(r["targets"] or "[]")
        r["links"] = [l for l in links if l["run_id"] == r["id"]]
    return runs


def get_run(run_id):
    return next((r for r in list_runs() if r["id"] == run_id), None)


def delete_run(run_id):
    with _lock, conn() as c:
        for t in ("results", "run_links"):
            c.execute(f"DELETE FROM {t} WHERE run_id=?", (run_id,))
        c.execute("DELETE FROM runs WHERE id=?", (run_id,))


def results(run_id, link_label=None):
    q, args = "SELECT * FROM results WHERE run_id=?", [run_id]
    if link_label:
        q += " AND link_label=?"
        args.append(link_label)
    with conn() as c:
        rows = [dict(r) for r in c.execute(q, args)]
    for r in rows:
        r["data"] = json.loads(r["data"])
    return rows


def target_history(target, kinds=("http", "ping")):
    with conn() as c:
        rows = [dict(r) for r in c.execute(
            f"SELECT r.run_id, r.link_label, r.kind, r.data, r.created_at, runs.name AS run_name "
            f"FROM results r JOIN runs ON runs.id=r.run_id "
            f"WHERE r.target=? AND r.kind IN ({','.join('?' * len(kinds))}) ORDER BY r.created_at",
            (target, *kinds))]
    for r in rows:
        r["data"] = json.loads(r["data"])
    return rows


def all_targets():
    with conn() as c:
        return [r[0] for r in c.execute("SELECT DISTINCT target FROM results ORDER BY target")]


def save_target_list(name, targets):
    with _lock, conn() as c:
        c.execute("INSERT OR REPLACE INTO target_lists VALUES (?,?)", (name, json.dumps(targets)))


def create_analysis(series):
    with _lock, conn() as c:
        return c.execute("INSERT INTO analyses (series, created_at, status, text) VALUES (?,?,?,?)",
                         (json.dumps(series), now(), "running", "")).lastrowid


def finish_analysis(aid, status, text):
    with _lock, conn() as c:
        c.execute("UPDATE analyses SET status=?, text=? WHERE id=?", (status, text, aid))


def _analysis(r):
    r = dict(r)
    r["series"] = json.loads(r["series"])
    return r


def get_analysis(aid):
    with conn() as c:
        r = c.execute("SELECT * FROM analyses WHERE id=?", (aid,)).fetchone()
    return _analysis(r) if r else None


def analyses_for_series(series):
    """Analyses covering exactly this set of series, newest first."""
    want = sorted(series)
    with conn() as c:
        rows = [_analysis(r) for r in c.execute("SELECT * FROM analyses ORDER BY id DESC")]
    return [r for r in rows if sorted(r["series"]) == want]


def analyses_for_run(run_id):
    with conn() as c:
        rows = [_analysis(r) for r in c.execute("SELECT * FROM analyses ORDER BY id DESC")]
    return [r for r in rows if any(s.split(":", 1)[0] == str(run_id) for s in r["series"])]


def target_lists():
    with conn() as c:
        return {r["name"]: json.loads(r["targets"]) for r in c.execute("SELECT * FROM target_lists")}

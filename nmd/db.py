"""SQLite storage. Uses only the standard library.

Timestamps are stored as integer Unix epoch seconds (UTC).
All queries are parameterised (no string formatting of user input).
"""
import sqlite3
import time
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('admin', 'viewer')),
    created_at    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    name                 TEXT NOT NULL,
    host                 TEXT NOT NULL,
    check_type           TEXT NOT NULL CHECK (check_type IN ('ping', 'tcp')),
    port                 INTEGER,
    enabled              INTEGER NOT NULL DEFAULT 1,
    status               TEXT NOT NULL DEFAULT 'unknown'
                         CHECK (status IN ('unknown', 'up', 'down')),
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_checked         INTEGER,
    last_latency_ms      REAL,
    status_since         INTEGER,
    created_at           INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS checks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id   INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    ts          INTEGER NOT NULL,
    ok          INTEGER NOT NULL,
    latency_ms  REAL,
    error       TEXT
);
CREATE INDEX IF NOT EXISTS idx_checks_device_ts ON checks(device_id, ts);
CREATE INDEX IF NOT EXISTS idx_checks_ts ON checks(ts);

CREATE TABLE IF NOT EXISTS incidents (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id   INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    started_at  INTEGER NOT NULL,
    ended_at    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_incidents_device ON incidents(device_id);
"""


# Columns added after the first release. They are added with ALTER TABLE if missing,
# both for brand-new databases and for databases created by an older version, so an
# upgrade never loses existing devices, users or history.
_EXTRA_COLUMNS = {
    "checks": [
        ("loss_pct", "REAL"),
        ("jitter_ms", "REAL"),
    ],
    "devices": [
        ("degraded", "INTEGER NOT NULL DEFAULT 0"),
        ("consecutive_bad", "INTEGER NOT NULL DEFAULT 0"),
        ("latency_warn_ms", "REAL"),
        ("loss_warn_pct", "REAL"),
        ("last_loss_pct", "REAL"),
        ("last_jitter_ms", "REAL"),
    ],
}

# range name -> (seconds covered, bucket size in seconds)
METRIC_RANGES = {"1h": (3600, 60), "24h": (86400, 300), "7d": (604800, 1800)}


def _ensure_columns(conn) -> None:
    for table, columns in _EXTRA_COLUMNS.items():  # names come from the constant above
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, declaration in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


def init_db(path: str) -> None:
    """Create the database file and tables if they do not exist."""
    import os

    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        _ensure_columns(conn)
        conn.commit()
    finally:
        conn.close()


def connect(path: str) -> sqlite3.Connection:
    # check_same_thread=False: the web framework may set up a request's connection on
    # one worker thread and use it on another. Each connection belongs to a single
    # request and is never used by two threads at once, so this is safe.
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# ---- users -----------------------------------------------------------------

def add_user(conn, username: str, password_hash: str, role: str, now: Optional[int] = None) -> int:
    cur = conn.execute(
        "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
        (username, password_hash, role, int(now if now is not None else time.time())),
    )
    conn.commit()
    return cur.lastrowid


def get_user(conn, username: str):
    return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


# ---- devices ---------------------------------------------------------------

def add_device(conn, name: str, host: str, check_type: str, port: Optional[int] = None,
               now: Optional[int] = None) -> int:
    cur = conn.execute(
        "INSERT INTO devices (name, host, check_type, port, created_at) VALUES (?, ?, ?, ?, ?)",
        (name, host, check_type, port, int(now if now is not None else time.time())),
    )
    conn.commit()
    return cur.lastrowid


def get_device(conn, device_id: int):
    return conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()


def list_devices(conn, only_enabled: bool = False):
    sql = "SELECT * FROM devices"
    if only_enabled:
        sql += " WHERE enabled = 1"
    return conn.execute(sql + " ORDER BY name COLLATE NOCASE").fetchall()


def delete_device(conn, device_id: int) -> bool:
    cur = conn.execute("DELETE FROM devices WHERE id = ?", (device_id,))
    conn.commit()
    return cur.rowcount > 0


# ---- checks and state ------------------------------------------------------

def record_check(conn, device_id: int, ts: int, ok: bool, latency_ms: Optional[float],
                 error: Optional[str], loss_pct: Optional[float] = None,
                 jitter_ms: Optional[float] = None) -> None:
    conn.execute(
        "INSERT INTO checks (device_id, ts, ok, latency_ms, error, loss_pct, jitter_ms) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (device_id, ts, 1 if ok else 0, latency_ms, error, loss_pct, jitter_ms),
    )


def update_device_state(conn, device_id: int, *, status: str, failures: int, ts: int,
                        latency_ms: Optional[float], status_changed: bool,
                        degraded: int = 0, consecutive_bad: int = 0,
                        loss_pct: Optional[float] = None,
                        jitter_ms: Optional[float] = None) -> None:
    values = [status, failures, ts, latency_ms, loss_pct, jitter_ms, degraded, consecutive_bad]
    sql = ("UPDATE devices SET status=?, consecutive_failures=?, last_checked=?, "
           "last_latency_ms=?, last_loss_pct=?, last_jitter_ms=?, degraded=?, "
           "consecutive_bad=?")
    if status_changed:
        sql += ", status_since=?"
        values.append(ts)
    conn.execute(sql + " WHERE id=?", values + [device_id])


def set_thresholds(conn, device_id: int, latency_warn_ms: Optional[float],
                   loss_warn_pct: Optional[float]) -> bool:
    """Set per-device warning limits. None means "use the global default"."""
    cur = conn.execute(
        "UPDATE devices SET latency_warn_ms=?, loss_warn_pct=? WHERE id=?",
        (latency_warn_ms, loss_warn_pct, device_id),
    )
    conn.commit()
    return cur.rowcount > 0


def open_incident(conn, device_id: int, ts: int) -> int:
    cur = conn.execute(
        "INSERT INTO incidents (device_id, started_at) VALUES (?, ?)", (device_id, ts)
    )
    return cur.lastrowid


def close_incident(conn, device_id: int, ts: int) -> None:
    conn.execute(
        "UPDATE incidents SET ended_at=? WHERE device_id=? AND ended_at IS NULL",
        (ts, device_id),
    )


def device_history(conn, device_id: int, limit: int = 100):
    limit = max(1, min(int(limit), 1000))
    return conn.execute(
        "SELECT ts, ok, latency_ms, error FROM checks WHERE device_id=? "
        "ORDER BY ts DESC LIMIT ?",
        (device_id, limit),
    ).fetchall()


def list_incidents(conn, limit: int = 100):
    limit = max(1, min(int(limit), 1000))
    return conn.execute(
        "SELECT i.id, i.device_id, d.name AS device_name, i.started_at, i.ended_at "
        "FROM incidents i JOIN devices d ON d.id = i.device_id "
        "ORDER BY i.started_at DESC LIMIT ?",
        (limit,),
    ).fetchall()


def uptime_percent(conn, device_id: int, since_ts: int) -> Optional[float]:
    row = conn.execute(
        "SELECT COUNT(*) AS total, COALESCE(SUM(ok), 0) AS good FROM checks "
        "WHERE device_id=? AND ts>=?",
        (device_id, since_ts),
    ).fetchone()
    if not row["total"]:
        return None
    return round(100.0 * row["good"] / row["total"], 2)


def prune_checks(conn, older_than_ts: int) -> int:
    cur = conn.execute("DELETE FROM checks WHERE ts < ?", (older_than_ts,))
    conn.commit()
    return cur.rowcount


def device_metrics(conn, device_id: int, range_name: str, now: Optional[int] = None):
    """Check results grouped into time buckets, for drawing graphs.

    Returns a list of dicts: t (bucket start), latency_avg, latency_max, loss_pct,
    jitter_ms, uptime_pct, samples. Unknown range names fall back to 24h.
    """
    seconds, bucket = METRIC_RANGES.get(range_name, METRIC_RANGES["24h"])
    now = int(now if now is not None else time.time())
    rows = conn.execute(
        "SELECT (ts / ?) * ? AS t, "
        "       AVG(latency_ms) AS latency_avg, MAX(latency_ms) AS latency_max, "
        "       AVG(loss_pct) AS loss_pct, AVG(jitter_ms) AS jitter_ms, "
        "       100.0 * SUM(ok) / COUNT(*) AS uptime_pct, COUNT(*) AS samples "
        "FROM checks WHERE device_id = ? AND ts >= ? GROUP BY t ORDER BY t",
        (bucket, bucket, device_id, now - seconds),
    ).fetchall()

    def rounded(value, digits=2):
        return None if value is None else round(value, digits)

    return [
        {"t": r["t"], "latency_avg": rounded(r["latency_avg"]), "latency_max": rounded(r["latency_max"]),
         "loss_pct": rounded(r["loss_pct"], 1), "jitter_ms": rounded(r["jitter_ms"]),
         "uptime_pct": rounded(r["uptime_pct"], 1), "samples": r["samples"]}
        for r in rows
    ]

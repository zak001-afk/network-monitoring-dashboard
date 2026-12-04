import sqlite3

from nmd import db

# The database layout as created by phase 1, before loss/jitter/degraded existed.
PHASE1_SCHEMA = """
CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('admin','viewer')),
    created_at INTEGER NOT NULL);
CREATE TABLE devices (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, host TEXT NOT NULL,
    check_type TEXT NOT NULL CHECK (check_type IN ('ping','tcp')), port INTEGER,
    enabled INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'unknown' CHECK (status IN ('unknown','up','down')),
    consecutive_failures INTEGER NOT NULL DEFAULT 0, last_checked INTEGER, last_latency_ms REAL,
    status_since INTEGER, created_at INTEGER NOT NULL);
CREATE TABLE checks (id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    ts INTEGER NOT NULL, ok INTEGER NOT NULL, latency_ms REAL, error TEXT);
CREATE TABLE incidents (id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    started_at INTEGER NOT NULL, ended_at INTEGER);
"""


def columns(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_upgrade_keeps_existing_data_and_adds_columns(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.executescript(PHASE1_SCHEMA)
    old.execute("INSERT INTO users (username,password_hash,role,created_at) VALUES ('admin','h','admin',1)")
    old.execute("INSERT INTO devices (name,host,check_type,status,created_at) VALUES ('router','10.0.0.1','ping','up',1)")
    old.execute("INSERT INTO checks (device_id,ts,ok,latency_ms) VALUES (1,100,1,5.0)")
    old.commit()
    old.close()

    db.init_db(path)
    db.init_db(path)  # running the upgrade twice must be harmless

    conn = db.connect(path)
    assert {"loss_pct", "jitter_ms"} <= columns(conn, "checks")
    assert {"degraded", "consecutive_bad", "latency_warn_ms", "loss_warn_pct",
            "last_loss_pct", "last_jitter_ms"} <= columns(conn, "devices")
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "idx_checks_ts" in indexes  # used by the retention cleanup
    assert db.get_user(conn, "admin")["role"] == "admin"
    device = db.get_device(conn, 1)
    assert device["name"] == "router" and device["degraded"] == 0 and device["latency_warn_ms"] is None
    assert conn.execute("SELECT COUNT(*) FROM checks").fetchone()[0] == 1
    conn.close()


def test_fresh_database_has_same_columns(tmp_path):
    path = str(tmp_path / "new.db")
    db.init_db(path)
    conn = db.connect(path)
    assert "loss_pct" in columns(conn, "checks") and "degraded" in columns(conn, "devices")
    conn.close()


def test_metrics_are_bucketed_and_aggregated(tmp_path):
    path = str(tmp_path / "m.db")
    db.init_db(path)
    conn = db.connect(path)
    dev = db.add_device(conn, "r", "10.0.0.1", "ping")
    now = 100_000
    # two checks in the same 60 s bucket, one in the next, one outside the 1h range
    db.record_check(conn, dev, now - 130, True, 10.0, None, 0.0, 1.0)
    db.record_check(conn, dev, now - 125, True, 30.0, None, 50.0, 3.0)
    db.record_check(conn, dev, now - 60, False, None, "no reply", 100.0, None)
    db.record_check(conn, dev, now - 7200, True, 99.0, None, 0.0, 0.0)
    conn.commit()

    points = db.device_metrics(conn, dev, "1h", now=now)
    assert len(points) == 2
    first, second = points
    assert first["samples"] == 2 and first["latency_avg"] == 20.0 and first["latency_max"] == 30.0
    assert first["loss_pct"] == 25.0 and first["jitter_ms"] == 2.0 and first["uptime_pct"] == 100.0
    assert second["uptime_pct"] == 0.0 and second["latency_avg"] is None
    assert first["t"] % 60 == 0 and second["t"] > first["t"]
    # unknown range names fall back to 24h, which includes the old check
    assert len(db.device_metrics(conn, dev, "bogus", now=now)) == 3
    conn.close()


def test_set_thresholds(tmp_path):
    path = str(tmp_path / "t.db")
    db.init_db(path)
    conn = db.connect(path)
    dev = db.add_device(conn, "r", "10.0.0.1", "ping")
    assert db.set_thresholds(conn, dev, 250.0, 10.0)
    row = db.get_device(conn, dev)
    assert row["latency_warn_ms"] == 250.0 and row["loss_warn_pct"] == 10.0
    assert db.set_thresholds(conn, dev, None, None)
    assert db.get_device(conn, dev)["latency_warn_ms"] is None
    assert not db.set_thresholds(conn, 999, 1.0, 1.0)
    conn.close()

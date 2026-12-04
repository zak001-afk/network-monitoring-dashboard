import pytest

from nmd import collector, db
from nmd.alerts import build_message, format_duration
from nmd.checks import CheckResult
from nmd.collector import run_once
from nmd.config import ConfigError, Settings, load_settings


@pytest.fixture
def conn(tmp_path):
    path = str(tmp_path / "t.db")
    db.init_db(path)
    c = db.connect(path)
    yield c
    c.close()


def make_checker(sequence):
    """Returns a check function that answers from a list: True = reply, False = no reply."""
    answers = iter(sequence)

    def check(device, ping_timeout, tcp_timeout):
        item = next(answers)
        if isinstance(item, CheckResult):
            return item
        ok = item
        return CheckResult(ok=ok, latency_ms=5.0 if ok else None, error=None if ok else "no reply",
                           loss_pct=0.0 if ok else 100.0)

    return check


def test_down_only_after_threshold_and_alert_once(conn):
    dev = db.add_device(conn, "router", "192.168.1.1", "ping")
    settings = Settings(fail_threshold=3)
    events = []
    check = make_checker([True, False, False, False, False, False])

    run_once(conn, settings, events.append, check, now=100)  # up
    assert db.get_device(conn, dev)["status"] == "up"
    run_once(conn, settings, events.append, check, now=110)  # fail 1
    run_once(conn, settings, events.append, check, now=120)  # fail 2
    assert db.get_device(conn, dev)["status"] == "up" and events == []
    run_once(conn, settings, events.append, check, now=130)  # fail 3 -> down
    assert db.get_device(conn, dev)["status"] == "down"
    assert [e["type"] for e in events] == ["down"]
    run_once(conn, settings, events.append, check, now=140)  # still down, no second alert
    run_once(conn, settings, events.append, check, now=150)
    assert len(events) == 1
    assert len(db.list_incidents(conn)) == 1


def test_recovery_alert_and_incident_closed(conn):
    dev = db.add_device(conn, "router", "192.168.1.1", "ping")
    settings = Settings(fail_threshold=2)
    events = []
    check = make_checker([True, False, False, True])
    for t in (100, 110, 120, 200):
        run_once(conn, settings, events.append, check, now=t)
    assert [e["type"] for e in events] == ["down", "recovered"]
    assert events[1]["downtime_seconds"] == 80  # 200 - 120
    incident = db.list_incidents(conn)[0]
    assert incident["started_at"] == 120 and incident["ended_at"] == 200
    assert db.get_device(conn, dev)["status"] == "up"


def test_single_lost_packet_does_not_alert(conn):
    db.add_device(conn, "router", "192.168.1.1", "ping")
    events = []
    check = make_checker([True, False, True, True])
    for t in (1, 2, 3, 4):
        run_once(conn, Settings(fail_threshold=3), events.append, check, now=t)
    assert events == []


def test_new_device_that_never_answers_goes_down_after_threshold(conn):
    dev = db.add_device(conn, "ghost", "10.9.9.9", "ping")
    events = []
    check = make_checker([False, False, False])
    for t in (1, 2, 3):
        run_once(conn, Settings(fail_threshold=3), events.append, check, now=t)
    assert db.get_device(conn, dev)["status"] == "down" and len(events) == 1


def test_crashing_check_and_crashing_notifier_do_not_stop_monitoring(conn):
    db.add_device(conn, "a", "10.0.0.1", "ping")
    db.add_device(conn, "b", "10.0.0.2", "ping")

    def check(device, p, t):
        if device["name"] == "a":
            raise RuntimeError("bug")
        return CheckResult(ok=True, latency_ms=1.0)

    def bad_notify(event):
        raise RuntimeError("smtp exploded")

    assert run_once(conn, Settings(fail_threshold=1), bad_notify, check, now=5) == 2
    states = {r["name"]: r["status"] for r in db.list_devices(conn)}
    assert states == {"a": "down", "b": "up"}


def test_one_failing_device_does_not_stop_the_round(conn, monkeypatch):
    """If storing one device fails, the other devices must still be recorded."""
    db.add_device(conn, "a", "10.0.0.1", "ping")
    db.add_device(conn, "b", "10.0.0.2", "ping")
    real_process_result = collector.process_result

    def flaky(conn_, device, result, now, settings, notify):
        if device["name"] == "a":
            raise RuntimeError("database problem")
        return real_process_result(conn_, device, result, now, settings, notify)

    monkeypatch.setattr(collector, "process_result", flaky)
    assert run_once(conn, Settings(), lambda e: None, make_checker([True, True]), now=5) == 2

    states = {r["name"]: r["status"] for r in db.list_devices(conn)}
    assert states == {"a": "unknown", "b": "up"}
    a_id = db.list_devices(conn)[0]["id"]
    assert db.device_history(conn, a_id, 10) == []


def test_history_uptime_and_prune(conn):
    dev = db.add_device(conn, "r", "10.0.0.1", "ping")
    check = make_checker([True, True, True, False])
    for t in (100, 200, 300, 400):
        run_once(conn, Settings(fail_threshold=9), lambda e: None, check, now=t)
    assert db.uptime_percent(conn, dev, 0) == 75.0
    assert len(db.device_history(conn, dev, 10)) == 4
    assert db.prune_checks(conn, 250) == 2
    assert len(db.device_history(conn, dev, 10)) == 2


def test_disabled_devices_are_skipped(conn):
    dev = db.add_device(conn, "r", "10.0.0.1", "ping")
    conn.execute("UPDATE devices SET enabled=0 WHERE id=?", (dev,))
    conn.commit()
    assert run_once(conn, Settings(), lambda e: None, make_checker([]), now=1) == 0


def test_deleting_device_removes_its_data(conn):
    dev = db.add_device(conn, "r", "10.0.0.1", "ping")
    run_once(conn, Settings(fail_threshold=1), lambda e: None, make_checker([False]), now=1)
    assert db.delete_device(conn, dev)
    assert conn.execute("SELECT COUNT(*) FROM checks").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 0


def test_users_unique_and_role_checked(conn):
    db.add_user(conn, "alice", "hash", "admin")
    with pytest.raises(Exception):
        db.add_user(conn, "alice", "hash", "viewer")
    with pytest.raises(Exception):
        db.add_user(conn, "bob", "hash", "superuser")


def test_alert_messages():
    subject, body = build_message({"type": "down", "device": "router", "host": "10.0.0.1",
                                   "ts": 0, "downtime_seconds": None})
    assert subject == "[DOWN] router" and "10.0.0.1" in body
    subject, body = build_message({"type": "recovered", "device": "router", "host": "10.0.0.1",
                                   "ts": 0, "downtime_seconds": 3700})
    assert subject == "[RECOVERED] router" and "1h 1m" in body
    assert format_duration(45) == "45s" and format_duration(125) == "2m 5s"


def test_config_defaults_and_validation():
    s = load_settings({})
    assert s.fail_threshold == 3 and not s.email_enabled
    assert (s.latency_warn_ms, s.loss_warn_pct, s.degraded_threshold) == (100, 20, 3)
    # 0% is a valid loss limit: warn on any packet loss at all.
    assert load_settings({"NMD_LOSS_WARN_PCT": "0"}).loss_warn_pct == 0
    with pytest.raises(ConfigError):
        load_settings({}, require_secret=True)
    with pytest.raises(ConfigError):
        load_settings({"NMD_SECRET_KEY": "short"}, require_secret=True)
    with pytest.raises(ConfigError):
        load_settings({"NMD_CHECK_INTERVAL": "abc"})
    with pytest.raises(ConfigError):
        load_settings({"NMD_CHECK_INTERVAL": "0"})
    ok = load_settings({"NMD_SECRET_KEY": "k" * 32, "NMD_SMTP_HOST": "smtp.x.com",
                        "NMD_ALERT_FROM": "a@x.com", "NMD_ALERT_TO": "b@x.com, c@x.com"},
                       require_secret=True)
    assert ok.email_enabled and ok.alert_to == ("b@x.com", "c@x.com")


def test_load_dotenv(tmp_path):
    from nmd.config import load_dotenv

    f = tmp_path / ".env"
    f.write_text('# comment\nNMD_SECRET_KEY=abc=def\nNMD_ALERT_TO="a@x.com"\n\nNMD_DB_PATH=\nBAD LINE\n'
                 'NMD_FAIL_THRESHOLD=9\n', encoding="utf-8-sig")
    env = {"NMD_FAIL_THRESHOLD": "2"}  # already set: must not be overridden
    load_dotenv(str(f), env)
    assert env["NMD_SECRET_KEY"] == "abc=def"
    assert env["NMD_ALERT_TO"] == "a@x.com"
    assert env["NMD_FAIL_THRESHOLD"] == "2"
    load_dotenv(str(tmp_path / "missing.env"), env)  # no crash


def test_connection_can_be_used_from_another_thread(tmp_path):
    """The web server may create a connection in one thread and use it in another."""
    import threading

    path = str(tmp_path / "t.db")
    db.init_db(path)
    c = db.connect(path)
    errors = []

    def use():
        try:
            db.list_devices(c)
            c.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=use)
    t.start()
    t.join()
    assert errors == []


def slow(ms=250.0, loss=0.0):
    return CheckResult(ok=True, latency_ms=ms, loss_pct=loss, jitter_ms=1.0)


def fast():
    return CheckResult(ok=True, latency_ms=5.0, loss_pct=0.0, jitter_ms=0.5)


def test_degraded_after_threshold_then_normal_on_first_good_check(conn):
    dev = db.add_device(conn, "wan", "10.0.0.1", "ping")
    settings = Settings(degraded_threshold=3, latency_warn_ms=100)
    events = []
    check = make_checker([fast(), slow(), slow(), slow(), slow(), fast()])

    run_once(conn, settings, events.append, check, now=1)
    run_once(conn, settings, events.append, check, now=2)  # bad 1
    run_once(conn, settings, events.append, check, now=3)  # bad 2
    assert events == [] and not db.get_device(conn, dev)["degraded"]
    run_once(conn, settings, events.append, check, now=4)  # bad 3 -> degraded
    assert [e["type"] for e in events] == ["degraded"]
    assert "latency 250 ms (limit 100 ms)" in events[0]["detail"]
    assert db.get_device(conn, dev)["degraded"] == 1 and db.get_device(conn, dev)["status"] == "up"
    run_once(conn, settings, events.append, check, now=5)  # still bad: no second alert
    assert len(events) == 1
    run_once(conn, settings, events.append, check, now=6)  # good -> normal
    assert [e["type"] for e in events] == ["degraded", "normal"]
    assert db.get_device(conn, dev)["degraded"] == 0


def test_packet_loss_alone_can_degrade(conn):
    dev = db.add_device(conn, "wifi", "10.0.0.2", "ping")
    settings = Settings(degraded_threshold=2, loss_warn_pct=20)
    events = []
    check = make_checker([slow(ms=5.0, loss=25.0)] * 2)
    run_once(conn, settings, events.append, check, now=1)
    run_once(conn, settings, events.append, check, now=2)
    assert events[0]["type"] == "degraded" and "packet loss 25% (limit 20%)" in events[0]["detail"]
    assert db.get_device(conn, dev)["last_loss_pct"] == 25.0


def test_one_bad_check_in_between_resets_the_count(conn):
    db.add_device(conn, "wan", "10.0.0.1", "ping")
    events = []
    check = make_checker([slow(), slow(), fast(), slow(), slow()])
    for t in range(1, 6):
        run_once(conn, Settings(degraded_threshold=3), events.append, check, now=t)
    assert events == []


def test_per_device_limits_override_the_defaults(conn):
    dev = db.add_device(conn, "satellite", "10.0.0.9", "ping")
    db.set_thresholds(conn, dev, 800.0, None)  # this link is slow by nature
    events = []
    check = make_checker([slow(ms=500.0)] * 3)
    for t in (1, 2, 3):
        run_once(conn, Settings(degraded_threshold=3, latency_warn_ms=100), events.append, check, now=t)
    assert events == []  # 500 ms is fine for this device (limit 800)


def test_going_down_clears_degraded_and_does_not_send_normal(conn):
    dev = db.add_device(conn, "wan", "10.0.0.1", "ping")
    settings = Settings(degraded_threshold=1, fail_threshold=2)
    events = []
    check = make_checker([slow(), False, False, fast()])
    for t in (1, 2, 3, 4):
        run_once(conn, settings, events.append, check, now=t)
    assert [e["type"] for e in events] == ["degraded", "down", "recovered"]
    assert db.get_device(conn, dev)["degraded"] == 0


def test_metrics_are_stored_per_check(conn):
    dev = db.add_device(conn, "wan", "10.0.0.1", "ping")
    run_once(conn, Settings(), lambda e: None, make_checker([slow(ms=20.0, loss=25.0)]), now=1)
    row = db.device_history(conn, dev, 1)[0]
    assert row["latency_ms"] == 20.0
    assert conn.execute("SELECT loss_pct, jitter_ms FROM checks").fetchone()[:] == (25.0, 1.0)


def test_degraded_and_normal_alert_messages():
    subject, body = build_message({"type": "degraded", "device": "wan", "host": "10.0.0.1", "ts": 0,
                                   "downtime_seconds": None, "detail": "latency 250 ms (limit 100 ms)"})
    assert subject == "[DEGRADED] wan" and "latency 250 ms" in body
    subject, body = build_message({"type": "normal", "device": "wan", "host": "10.0.0.1", "ts": 0,
                                   "downtime_seconds": None, "detail": None})
    assert subject == "[NORMAL] wan"

"""The collector: checks every enabled device on a loop and records the results.

Run with:  python -m nmd.collector

A device is only marked DOWN after `fail_threshold` failed checks in a row, which
prevents false alarms from one lost packet. It is marked UP again on the first
successful check. Alerts are sent only when the state changes.
"""
import logging
import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, Optional

from . import db
from .alerts import make_notifier
from .checks import CheckResult, run_check
from .config import Settings, load_settings

log = logging.getLogger("nmd.collector")


def process_result(conn, device, result: CheckResult, now: int, fail_threshold: int,
                   notify: Callable[[Dict], None]) -> None:
    """Record one check result, update the device state and raise alerts on changes."""
    db.record_check(conn, device["id"], now, result.ok, result.latency_ms, result.error)

    status = device["status"]
    failures = device["consecutive_failures"]
    new_status = status
    event: Optional[Dict] = None

    if result.ok:
        failures = 0
        if status == "down":
            new_status = "up"
            since = device["status_since"]
            event = {"type": "recovered", "device": device["name"], "host": device["host"],
                     "ts": now, "downtime_seconds": (now - since) if since else None}
            db.close_incident(conn, device["id"], now)
        elif status == "unknown":
            new_status = "up"
    else:
        failures += 1
        if failures >= fail_threshold and status != "down":
            new_status = "down"
            event = {"type": "down", "device": device["name"], "host": device["host"],
                     "ts": now, "downtime_seconds": None}
            db.open_incident(conn, device["id"], now)

    db.update_device_state(conn, device["id"], status=new_status, failures=failures, ts=now,
                           latency_ms=result.latency_ms, status_changed=new_status != status)
    conn.commit()

    if event:
        try:
            notify(event)
        except Exception:
            log.exception("notifier failed")


def run_once(conn, settings: Settings, notify: Callable[[Dict], None],
             check_fn: Callable = run_check, now: Optional[int] = None) -> int:
    """Check all enabled devices once. Returns how many devices were checked."""
    devices = db.list_devices(conn, only_enabled=True)
    if not devices:
        return 0

    def check(device):
        try:
            return check_fn(device, settings.ping_timeout, settings.tcp_timeout)
        except Exception as exc:  # a bug in one check must not stop the others
            log.exception("check crashed for %s", device["name"])
            return CheckResult(ok=False, error=f"check error: {exc}")

    with ThreadPoolExecutor(max_workers=min(32, len(devices))) as pool:
        results = list(pool.map(check, devices))

    stamp = int(time.time()) if now is None else now
    for device, result in zip(devices, results):
        process_result(conn, device, result, stamp, settings.fail_threshold, notify)
    return len(devices)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    db.init_db(settings.db_path)
    notify = make_notifier(settings)
    stop = threading.Event()

    def _stop(*_):
        log.info("stopping")
        stop.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    log.info("collector started (interval %ss, down after %s failures, email %s)",
             settings.check_interval, settings.fail_threshold,
             "on" if settings.email_enabled else "off")
    last_prune = 0.0
    while not stop.is_set():
        started = time.monotonic()
        conn = db.connect(settings.db_path)
        try:
            count = run_once(conn, settings, notify)
            log.info("checked %d device(s)", count)
            if time.time() - last_prune > 3600:
                removed = db.prune_checks(conn, int(time.time()) - settings.retention_days * 86400)
                last_prune = time.time()
                if removed:
                    log.info("removed %d old check results", removed)
        except Exception:
            log.exception("collection round failed")
        finally:
            conn.close()
        stop.wait(max(0.0, settings.check_interval - (time.monotonic() - started)))


if __name__ == "__main__":
    main()

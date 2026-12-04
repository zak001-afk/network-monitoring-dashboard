"""The collector: checks every enabled device on a loop and records the results.

Run with:  python -m nmd.collector

A device is only marked DOWN after `fail_threshold` failed checks in a row, which
prevents false alarms from one lost packet. It is marked UP again on the first
successful check. A device that answers but is slow or loses packets is marked
DEGRADED after `degraded_threshold` bad checks in a row. Alerts are sent only when
the state changes.
"""
import logging
import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional

from . import db
from .alerts import make_notifier
from .checks import CheckResult, run_check
from .config import Settings, load_settings

log = logging.getLogger("nmd.collector")


def performance_problems(device, result: CheckResult, settings: Settings) -> List[str]:
    """Reasons why a *successful* check is still worse than the warning limits."""
    latency_limit = device["latency_warn_ms"]
    if latency_limit is None:
        latency_limit = settings.latency_warn_ms
    loss_limit = device["loss_warn_pct"]
    if loss_limit is None:
        loss_limit = settings.loss_warn_pct
    problems = []
    if result.latency_ms is not None and result.latency_ms > latency_limit:
        problems.append(f"latency {result.latency_ms:.0f} ms (limit {latency_limit:g} ms)")
    if result.loss_pct is not None and result.loss_pct > loss_limit:
        problems.append(f"packet loss {result.loss_pct:g}% (limit {loss_limit:g}%)")
    return problems


def process_result(conn, device, result: CheckResult, now: int, settings: Settings,
                   notify: Callable[[Dict], None]) -> None:
    """Record one check result, update the device state and raise alerts on changes.

    Two separate things are tracked:
    - up / down: down after `fail_threshold` failed checks in a row, up again on the first success.
    - degraded: while up, `degraded_threshold` bad-performance checks in a row mark the device
      degraded; the first good check clears it.
    Alerts are sent only when one of these changes.
    """
    db.record_check(conn, device["id"], now, result.ok, result.latency_ms, result.error,
                    result.loss_pct, result.jitter_ms)

    status = device["status"]
    failures = device["consecutive_failures"]
    degraded = bool(device["degraded"])
    bad_count = device["consecutive_bad"]
    new_status = status
    events: List[Dict] = []

    def event(kind: str, detail: Optional[str] = None, downtime: Optional[int] = None) -> Dict:
        return {"type": kind, "device": device["name"], "host": device["host"], "ts": now,
                "downtime_seconds": downtime, "detail": detail}

    if result.ok:
        failures = 0
        if status == "down":
            new_status = "up"
            since = device["status_since"]
            events.append(event("recovered", downtime=(now - since) if since else None))
            db.close_incident(conn, device["id"], now)
            degraded, bad_count = False, 0
        elif status == "unknown":
            new_status = "up"

        problems = performance_problems(device, result, settings)
        if problems:
            bad_count += 1
            if bad_count >= settings.degraded_threshold and not degraded:
                degraded = True
                events.append(event("degraded", detail="; ".join(problems)))
        else:
            bad_count = 0
            if degraded:
                degraded = False
                events.append(event("normal"))
    else:
        failures += 1
        if failures >= settings.fail_threshold and status != "down":
            new_status = "down"
            events.append(event("down"))
            db.open_incident(conn, device["id"], now)
            degraded, bad_count = False, 0

    db.update_device_state(conn, device["id"], status=new_status, failures=failures, ts=now,
                           latency_ms=result.latency_ms, status_changed=new_status != status,
                           degraded=int(degraded), consecutive_bad=bad_count,
                           loss_pct=result.loss_pct, jitter_ms=result.jitter_ms)
    conn.commit()

    for item in events:
        try:
            notify(item)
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
        try:
            process_result(conn, device, result, stamp, settings, notify)
        except Exception:  # one bad device must not stop the others
            conn.rollback()
            log.exception("could not record result for %s", device["name"])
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

"""Alert delivery. Phase 1: email (SMTP). More channels can be added later by
writing another function with the same `notify(event)` shape.

An event is a dict:
    {"type": "down" | "recovered", "device": str, "host": str, "ts": int,
     "downtime_seconds": int | None, "detail": str | None}

Event types: "down", "recovered", "degraded" (slow or lossy), "normal" (degraded cleared).
"""
import logging
import smtplib
import ssl
import time
from email.message import EmailMessage
from typing import Callable, Dict

from .config import Settings

log = logging.getLogger("nmd.alerts")


def format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {sec}s"
    return f"{sec}s"


def build_message(event: Dict) -> tuple:
    """Return (subject, body) for an event."""
    when = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(event["ts"]))
    if event["type"] == "down":
        subject = f"[DOWN] {event['device']}"
        body = (f"Device {event['device']} ({event['host']}) is not responding.\n"
                f"Detected at: {when}\n")
    elif event["type"] == "degraded":
        subject = f"[DEGRADED] {event['device']}"
        body = (f"Device {event['device']} ({event['host']}) is reachable but performing badly.\n"
                f"Problem: {event.get('detail') or 'above warning limits'}\n"
                f"Detected at: {when}\n")
    elif event["type"] == "normal":
        subject = f"[NORMAL] {event['device']}"
        body = (f"Device {event['device']} ({event['host']}) is performing normally again.\n"
                f"Back to normal at: {when}\n")
    else:
        subject = f"[RECOVERED] {event['device']}"
        body = (f"Device {event['device']} ({event['host']}) is back online.\n"
                f"Recovered at: {when}\n")
        if event.get("downtime_seconds") is not None:
            body += f"It was down for {format_duration(event['downtime_seconds'])}.\n"
    return subject, body


def send_email(settings: Settings, subject: str, body: str) -> None:
    msg = EmailMessage()  # raises on newlines in headers, which blocks header injection
    msg["Subject"] = subject
    msg["From"] = settings.alert_from
    msg["To"] = ", ".join(settings.alert_to)
    msg.set_content(body)
    context = ssl.create_default_context()
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=context,
                              timeout=15) as server:
            _login_and_send(server, settings, msg)
    else:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            server.starttls(context=context)
            _login_and_send(server, settings, msg)


def _login_and_send(server, settings: Settings, msg: EmailMessage) -> None:
    if settings.smtp_user:
        server.login(settings.smtp_user, settings.smtp_password)
    server.send_message(msg)


def make_notifier(settings: Settings) -> Callable[[Dict], None]:
    """Build the function the collector calls on every state change."""

    def notify(event: Dict) -> None:
        subject, body = build_message(event)
        log.warning("ALERT %s", subject)
        if not settings.email_enabled:
            return
        try:
            send_email(settings, subject, body)
        except Exception:  # never let a mail problem stop monitoring
            log.exception("could not send alert email")

    return notify

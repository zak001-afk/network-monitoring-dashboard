"""The actual network checks: ICMP ping and TCP port.

Ping uses the operating system's `ping` command, so the program does not need
root rights. Each ping check sends a short burst of packets, which makes it
possible to measure packet loss and jitter, not just "up or down".

The host is validated before use and the command is run without a shell, so a
malicious host name cannot inject commands.
"""
import ipaddress
import re
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

PING_COUNT = 4

_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_HOSTNAME_RE = re.compile(rf"^{_LABEL}(?:\.{_LABEL})*$")
# Matches "time=12.3 ms", "time<1ms", and localised forms such as "temps=12 ms".
_LATENCY_RE = re.compile(r"[=<]\s*(\d+(?:[.,]\d+)?)\s*ms", re.IGNORECASE)


@dataclass
class CheckResult:
    ok: bool
    latency_ms: Optional[float] = None   # average over the replies received
    error: Optional[str] = None
    loss_pct: Optional[float] = None     # 0 to 100
    jitter_ms: Optional[float] = None    # average change between consecutive replies


def valid_host(host: str) -> bool:
    """True for a plain IP address or a normal host name (no spaces, no options)."""
    if not isinstance(host, str) or not host or len(host) > 253:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return bool(_HOSTNAME_RE.match(host))


def _ping_command(host: str, timeout: int, platform: str, count: int):
    if platform.startswith("win"):
        return ["ping", "-n", str(count), "-w", str(timeout * 1000), host]
    return ["ping", "-c", str(count), "-W", str(timeout), host]


def calculate_jitter(latencies: List[float]) -> Optional[float]:
    """Mean absolute difference between consecutive latencies (needs two or more)."""
    if len(latencies) < 2:
        return None
    diffs = [abs(b - a) for a, b in zip(latencies, latencies[1:])]
    return round(sum(diffs) / len(diffs), 2)


def parse_ping_output(output: str, sent: int) -> CheckResult:
    """Turn the text printed by `ping` into a CheckResult.

    A reply line is recognised by "ttl=", which appears in a real reply on Linux,
    macOS and Windows in any language. Lines such as "Destination host unreachable"
    do not contain it, so they are not counted as replies.
    """
    latencies: List[float] = []
    replies = 0
    for line in output.splitlines():
        if "ttl=" not in line.lower():
            continue
        replies += 1
        match = _LATENCY_RE.search(line)
        if match:
            latencies.append(float(match.group(1).replace(",", ".")))
    replies = min(replies, sent)
    if replies == 0:
        return CheckResult(ok=False, error="no reply", loss_pct=100.0)
    loss = round(100.0 * (sent - replies) / sent, 1)
    average = round(sum(latencies) / len(latencies), 2) if latencies else None
    return CheckResult(ok=True, latency_ms=average, loss_pct=loss,
                       jitter_ms=calculate_jitter(latencies))


def ping_host(host: str, timeout: int = 2, runner: Callable = subprocess.run,
              platform: str = sys.platform, count: int = PING_COUNT) -> CheckResult:
    if not valid_host(host):
        return CheckResult(ok=False, error="invalid host")
    try:
        proc = runner(_ping_command(host, timeout, platform, count), capture_output=True,
                      text=True, timeout=count * (timeout + 1) + 3, check=False)
    except FileNotFoundError:
        return CheckResult(ok=False, error="ping command not found")
    except subprocess.TimeoutExpired:
        return CheckResult(ok=False, error="timeout", loss_pct=100.0)
    return parse_ping_output((proc.stdout or "") + (proc.stderr or ""), count)


def tcp_check(host: str, port: int, timeout: int = 3) -> CheckResult:
    if not valid_host(host):
        return CheckResult(ok=False, error="invalid host")
    start = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except socket.timeout:
        return CheckResult(ok=False, error="timeout", loss_pct=100.0)
    except OSError as exc:
        return CheckResult(ok=False, error=exc.strerror or "connection failed", loss_pct=100.0)
    return CheckResult(ok=True, latency_ms=round((time.monotonic() - start) * 1000, 2),
                       loss_pct=0.0)


def run_check(device, ping_timeout: int = 2, tcp_timeout: int = 3) -> CheckResult:
    """`device` is a database row (or any mapping with host, check_type, port)."""
    if device["check_type"] == "tcp":
        return tcp_check(device["host"], device["port"], tcp_timeout)
    return ping_host(device["host"], ping_timeout)

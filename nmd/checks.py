"""The actual network checks: ICMP ping and TCP port.

Ping uses the operating system's `ping` command, so the program does not need
root rights. The host is validated before use and the command is run without a
shell, so a malicious host name cannot inject commands.
"""
import ipaddress
import re
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable, Optional

_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_HOSTNAME_RE = re.compile(rf"^{_LABEL}(?:\.{_LABEL})*$")
# Matches "time=12.3 ms", "time<1ms", and localised forms such as "temps=12 ms".
_LATENCY_RE = re.compile(r"[=<]\s*(\d+(?:[.,]\d+)?)\s*ms", re.IGNORECASE)


@dataclass
class CheckResult:
    ok: bool
    latency_ms: Optional[float] = None
    error: Optional[str] = None


def valid_host(host: str) -> bool:
    """True for a plain IP address or a normal host name (no spaces, no options)."""
    if not isinstance(host, str) or not host or len(host) > 253:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return bool(_HOSTNAME_RE.match(host))


def _ping_command(host: str, timeout: int, platform: str):
    if platform.startswith("win"):
        return ["ping", "-n", "1", "-w", str(timeout * 1000), host]
    return ["ping", "-c", "1", "-W", str(timeout), host]


def parse_ping_output(returncode: int, output: str) -> CheckResult:
    text = output.lower()
    # "ttl=" appears in a real reply on Linux, macOS and Windows in any language.
    replied = returncode == 0 and "ttl=" in text
    match = _LATENCY_RE.search(output)
    if replied:
        latency = float(match.group(1).replace(",", ".")) if match else None
        return CheckResult(ok=True, latency_ms=latency)
    return CheckResult(ok=False, error="no reply")


def ping_host(host: str, timeout: int = 2, runner: Callable = subprocess.run,
              platform: str = sys.platform) -> CheckResult:
    if not valid_host(host):
        return CheckResult(ok=False, error="invalid host")
    try:
        proc = runner(_ping_command(host, timeout, platform), capture_output=True, text=True,
                      timeout=timeout + 3, check=False)
    except FileNotFoundError:
        return CheckResult(ok=False, error="ping command not found")
    except subprocess.TimeoutExpired:
        return CheckResult(ok=False, error="timeout")
    return parse_ping_output(proc.returncode, (proc.stdout or "") + (proc.stderr or ""))


def tcp_check(host: str, port: int, timeout: int = 3) -> CheckResult:
    if not valid_host(host):
        return CheckResult(ok=False, error="invalid host")
    start = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except socket.timeout:
        return CheckResult(ok=False, error="timeout")
    except OSError as exc:
        return CheckResult(ok=False, error=exc.strerror or "connection failed")
    return CheckResult(ok=True, latency_ms=round((time.monotonic() - start) * 1000, 2))


def run_check(device, ping_timeout: int = 2, tcp_timeout: int = 3) -> CheckResult:
    """`device` is a database row (or any mapping with host, check_type, port)."""
    if device["check_type"] == "tcp":
        return tcp_check(device["host"], device["port"], tcp_timeout)
    return ping_host(device["host"], ping_timeout)

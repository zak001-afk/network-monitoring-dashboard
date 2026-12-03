import subprocess
from types import SimpleNamespace

import pytest

from nmd.checks import parse_ping_output, ping_host, tcp_check, valid_host
from nmd.schemas import DeviceIn

LINUX_OK = ("64 bytes from 8.8.8.8: icmp_seq=1 ttl=117 time=12.4 ms\n"
            "1 packets transmitted, 1 received, 0% packet loss")
WINDOWS_FR_OK = "Réponse de 8.8.8.8 : octets=32 temps=14 ms TTL=117"
WINDOWS_LT = "Reply from 127.0.0.1: bytes=32 time<1ms TTL=128"
WINDOWS_UNREACHABLE = "Reply from 192.168.1.1: Destination host unreachable."


@pytest.mark.parametrize("host", ["8.8.8.8", "example.com", "my-server.lan", "fe80::1", "a"])
def test_valid_hosts(host):
    assert valid_host(host)


@pytest.mark.parametrize("host", [
    "", "-c 100", "-f", "host name", "a;rm -rf /", "$(id)", "a&&b", "x" * 300, "ex ample.com",
    "bad_host.com", None,
])
def test_invalid_hosts(host):
    assert not valid_host(host)


def test_parse_linux_reply():
    res = parse_ping_output(0, LINUX_OK)
    assert res.ok and res.latency_ms == 12.4


def test_parse_french_windows_reply():
    res = parse_ping_output(0, WINDOWS_FR_OK)
    assert res.ok and res.latency_ms == 14.0


def test_parse_sub_millisecond_reply():
    res = parse_ping_output(0, WINDOWS_LT)
    assert res.ok and res.latency_ms == 1.0


def test_windows_unreachable_is_failure_even_with_exit_code_0():
    assert not parse_ping_output(0, WINDOWS_UNREACHABLE).ok


def test_nonzero_exit_is_failure():
    assert not parse_ping_output(1, "100% packet loss").ok


def test_ping_host_builds_safe_linux_command_and_passes_no_shell():
    seen = {}

    def fake_runner(cmd, **kwargs):
        seen["cmd"], seen["kwargs"] = cmd, kwargs
        return SimpleNamespace(returncode=0, stdout=LINUX_OK, stderr="")

    res = ping_host("8.8.8.8", timeout=2, runner=fake_runner, platform="linux")
    assert res.ok
    assert seen["cmd"] == ["ping", "-c", "1", "-W", "2", "8.8.8.8"]
    assert "shell" not in seen["kwargs"]


def test_ping_host_windows_command():
    seen = {}

    def fake_runner(cmd, **kwargs):
        seen["cmd"] = cmd
        return SimpleNamespace(returncode=0, stdout=WINDOWS_LT, stderr="")

    ping_host("10.0.0.1", timeout=2, runner=fake_runner, platform="win32")
    assert seen["cmd"] == ["ping", "-n", "1", "-w", "2000", "10.0.0.1"]


def test_ping_host_refuses_option_injection_without_running_anything():
    def boom(*a, **k):
        raise AssertionError("must not run")

    res = ping_host("-c 100", runner=boom)
    assert not res.ok and res.error == "invalid host"


def test_ping_timeout_and_missing_binary():
    def timeout(*a, **k):
        raise subprocess.TimeoutExpired("ping", 1)

    def missing(*a, **k):
        raise FileNotFoundError

    assert ping_host("8.8.8.8", runner=timeout).error == "timeout"
    assert ping_host("8.8.8.8", runner=missing).error == "ping command not found"


def test_tcp_check_against_local_listener_and_closed_port():
    import socket

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        assert tcp_check("127.0.0.1", port, timeout=2).ok
    finally:
        server.close()
    assert not tcp_check("127.0.0.1", port, timeout=2).ok  # now closed


def test_device_schema_rules():
    assert DeviceIn(name=" Router ", host="192.168.1.1").name == "Router"
    assert DeviceIn(name="web", host="10.0.0.5", check_type="ping", port=80).port is None
    with pytest.raises(ValueError):
        DeviceIn(name="web", host="10.0.0.5", check_type="tcp")  # port missing
    with pytest.raises(ValueError):
        DeviceIn(name="x", host="-c 5")
    with pytest.raises(ValueError):
        DeviceIn(name="bad\nname", host="10.0.0.5")
    with pytest.raises(ValueError):
        DeviceIn(name="x", host="10.0.0.5", check_type="tcp", port=70000)

import subprocess
from types import SimpleNamespace

import pytest

from nmd.checks import calculate_jitter, parse_ping_output, ping_host, tcp_check, valid_host
from nmd.schemas import DeviceIn

LINUX_OK = ("64 bytes from 8.8.8.8: icmp_seq=1 ttl=117 time=12.4 ms\n"
            "1 packets transmitted, 1 received, 0% packet loss")
LINUX_BURST = """PING 8.8.8.8 (8.8.8.8) 56(84) bytes of data.
64 bytes from 8.8.8.8: icmp_seq=1 ttl=117 time=10.0 ms
64 bytes from 8.8.8.8: icmp_seq=2 ttl=117 time=14.0 ms
64 bytes from 8.8.8.8: icmp_seq=4 ttl=117 time=12.0 ms

--- 8.8.8.8 ping statistics ---
4 packets transmitted, 3 received, 25% packet loss, time 3004ms
rtt min/avg/max/mdev = 10.000/12.000/14.000/1.633 ms"""
WINDOWS_FR_BURST = """Envoi d'une requête 'Ping' 8.8.8.8 avec 32 octets de données :
Réponse de 8.8.8.8 : octets=32 temps=14 ms TTL=117
Délai d'attente de la demande dépassé.
Réponse de 8.8.8.8 : octets=32 temps=18 ms TTL=117
Réponse de 8.8.8.8 : octets=32 temps=16 ms TTL=117"""
WINDOWS_LT = "Reply from 127.0.0.1: bytes=32 time<1ms TTL=128"
WINDOWS_UNREACHABLE = "\n".join(["Reply from 192.168.1.1: Destination host unreachable."] * 4)
LINUX_UNREACHABLE = "From 192.168.1.1 icmp_seq=1 Destination Host Unreachable\n" * 4


@pytest.mark.parametrize("host", ["8.8.8.8", "example.com", "my-server.lan", "fe80::1", "a"])
def test_valid_hosts(host):
    assert valid_host(host)


@pytest.mark.parametrize("host", [
    "", "-c 100", "-f", "host name", "a;rm -rf /", "$(id)", "a&&b", "x" * 300, "ex ample.com",
    "bad_host.com", None,
])
def test_invalid_hosts(host):
    assert not valid_host(host)


def test_parse_single_linux_reply():
    res = parse_ping_output(LINUX_OK, 1)
    assert res.ok and res.latency_ms == 12.4 and res.loss_pct == 0.0 and res.jitter_ms is None


def test_parse_linux_burst_with_loss_and_jitter():
    res = parse_ping_output(LINUX_BURST, 4)
    assert res.ok
    assert res.latency_ms == 12.0
    assert res.loss_pct == 25.0
    assert res.jitter_ms == 3.0  # (|14-10| + |12-14|) / 2


def test_parse_french_windows_burst():
    res = parse_ping_output(WINDOWS_FR_BURST, 4)
    assert res.ok and res.loss_pct == 25.0
    assert res.latency_ms == 16.0 and res.jitter_ms == 3.0  # (|18-14| + |16-18|) / 2


def test_parse_sub_millisecond_reply():
    res = parse_ping_output(WINDOWS_LT, 1)
    assert res.ok and res.latency_ms == 1.0


def test_unreachable_replies_are_not_counted_as_replies():
    for text in (WINDOWS_UNREACHABLE, LINUX_UNREACHABLE, "100% packet loss", ""):
        res = parse_ping_output(text, 4)
        assert not res.ok and res.loss_pct == 100.0


def test_never_more_replies_than_packets_sent():
    dup = LINUX_OK + "\n" + LINUX_OK  # duplicated reply lines must not give negative loss
    assert parse_ping_output(dup, 1).loss_pct == 0.0


def test_calculate_jitter():
    assert calculate_jitter([10, 10, 10]) == 0.0
    assert calculate_jitter([10]) is None
    assert calculate_jitter([]) is None


def test_ping_host_builds_safe_linux_burst_command_and_passes_no_shell():
    seen = {}

    def fake_runner(cmd, **kwargs):
        seen["cmd"], seen["kwargs"] = cmd, kwargs
        return SimpleNamespace(returncode=0, stdout=LINUX_BURST, stderr="")

    res = ping_host("8.8.8.8", timeout=2, runner=fake_runner, platform="linux")
    assert res.ok and res.loss_pct == 25.0
    assert seen["cmd"] == ["ping", "-c", "4", "-W", "2", "8.8.8.8"]
    assert "shell" not in seen["kwargs"]


def test_ping_host_windows_command():
    seen = {}

    def fake_runner(cmd, **kwargs):
        seen["cmd"] = cmd
        return SimpleNamespace(returncode=0, stdout=WINDOWS_LT, stderr="")

    ping_host("10.0.0.1", timeout=2, runner=fake_runner, platform="win32")
    assert seen["cmd"] == ["ping", "-n", "4", "-w", "2000", "10.0.0.1"]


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
    assert ping_host("8.8.8.8", runner=timeout).loss_pct == 100.0
    assert ping_host("8.8.8.8", runner=missing).error == "ping command not found"


def test_tcp_check_against_local_listener_and_closed_port():
    import socket

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        result = tcp_check("127.0.0.1", port, timeout=2)
        assert result.ok and result.loss_pct == 0.0
    finally:
        server.close()
    closed = tcp_check("127.0.0.1", port, timeout=2)  # now closed
    assert not closed.ok and closed.loss_pct == 100.0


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

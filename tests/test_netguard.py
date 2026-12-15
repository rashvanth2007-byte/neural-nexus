import socket
import threading

import pytest

from core import netguard


def test_shield_installed_on_import():
    assert netguard.stats()["installed"]
    assert socket.socket.connect is netguard._connect
    assert socket.getaddrinfo is netguard._getaddrinfo


@pytest.mark.parametrize("host", ["93.184.216.34", "8.8.8.8", "2606:4700:4700::1111"])
def test_external_connect_blocked_and_counted(host):
    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
    before = netguard.stats()["blocked_attempts"]
    s = socket.socket(fam, socket.SOCK_STREAM)
    s.settimeout(1)
    try:
        with pytest.raises(netguard.OfflineViolation):
            s.connect((host, 80))
        assert s.connect_ex((host, 443)) != 0
    finally:
        s.close()
    st = netguard.stats()
    assert st["blocked_attempts"] == before + 2
    assert st["external_calls"] == 0
    assert st["recent_blocked"][-1]["host"] == host


def test_offline_violation_is_connection_error():
    assert issubclass(netguard.OfflineViolation, ConnectionRefusedError)


def test_dns_for_external_name_blocked():
    before = netguard.stats()["blocked_attempts"]
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo("example.com", 443)
    with pytest.raises(OSError):                       # create_connection resolves first -> blocked at DNS
        socket.create_connection(("example.com", 80), timeout=1)
    st = netguard.stats()
    assert st["blocked_attempts"] == before + 2
    assert st["recent_blocked"][-1]["via"] == "dns"


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "[::1]", "0.0.0.0", "app.localhost"])
def test_is_local_true(host):
    assert netguard.is_local(host)


@pytest.mark.parametrize("host", ["8.8.8.8", "192.168.1.10", "10.0.0.1", "example.com", "localhost.evil.com",
                                  "2606:4700:4700::1111"])
def test_is_local_false(host):
    assert not netguard.is_local(host)


def test_loopback_allowed():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    got = {}

    def accept():
        c, _ = srv.accept()
        got["data"] = c.recv(16)
        c.close()

    t = threading.Thread(target=accept, daemon=True)
    t.start()
    before = netguard.stats()
    cli = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    cli.settimeout(3)
    try:
        cli.connect(("127.0.0.1", port))
        cli.sendall(b"ping")
    finally:
        cli.close()
    t.join(3)
    srv.close()
    after = netguard.stats()
    assert got.get("data") == b"ping"
    assert after["blocked_attempts"] == before["blocked_attempts"]
    assert after["local_connections"] >= before["local_connections"] + 1


def test_localhost_name_resolves():
    assert socket.getaddrinfo("localhost", 80)
    assert socket.getaddrinfo("127.0.0.1", 80)


def test_udp_sendto_external_blocked():
    """UDP needs no connect(): sendto() must be guarded too (192.0.2.1 is TEST-NET-1, never routed)."""
    before = netguard.stats()["blocked_attempts"]
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    raised = False
    try:
        s.sendto(b"x", ("192.0.2.1", 9))
    except OSError:
        raised = True
    finally:
        s.close()
    assert raised and netguard.stats()["blocked_attempts"] == before + 1, (
        "CORE BUG netguard.install(): only connect/connect_ex/getaddrinfo are patched; socket.sendto/sendmsg "
        "to a non-loopback IP literal leaves the machine unblocked and uncounted")


def test_udp_sendto_loopback_allowed():
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(2)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        tx.sendto(b"hi", rx.getsockname())
        assert rx.recv(8) == b"hi"
    finally:
        tx.close()
        rx.close()

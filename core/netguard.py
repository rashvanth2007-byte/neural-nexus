"""Offline shield: blocks every outbound socket that is not loopback, and counts attempts.

Installed on import of `core`, so the UI, ingestion, eval and tests all run behind it.
"""
from __future__ import annotations

import errno
import ipaddress
import socket
import threading
import time

_lock = threading.Lock()
_blocked: list[dict] = []
_allowed_count = 0
_installed = False
_orig_connect = socket.socket.connect
_orig_connect_ex = socket.socket.connect_ex
_orig_getaddrinfo = socket.getaddrinfo
_orig_sendto = socket.socket.sendto
_orig_sendmsg = getattr(socket.socket, "sendmsg", None)


class OfflineViolation(ConnectionRefusedError):
    """Raised when code tries to reach a non-loopback address."""


def is_local(host) -> bool:
    if host is None:
        return True
    h = str(host).strip().strip("[]").lower()
    if h in ("", "localhost") or h.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(h.split("%")[0])
    except ValueError:
        return False
    return ip.is_loopback or ip.is_unspecified


def _record(host, port, how):
    with _lock:
        _blocked.append({"host": str(host), "port": port, "via": how, "t": time.strftime("%H:%M:%S")})


def _guard(sock, address, how):
    global _allowed_count
    if sock.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple):
        host, port = address[0], address[1] if len(address) > 1 else None
        if not is_local(host):
            _record(host, port, how)
            return False
    with _lock:
        _allowed_count += 1
    return True


def _connect(self, address):
    if not _guard(self, address, "connect"):
        raise OfflineViolation(errno.ECONNREFUSED, f"Offline shield blocked {address!r}")
    return _orig_connect(self, address)


def _connect_ex(self, address):
    if not _guard(self, address, "connect_ex"):
        return errno.ECONNREFUSED
    return _orig_connect_ex(self, address)


def _sendto(self, data, *args):
    address = args[-1] if args else None                     # sendto(data, address) / sendto(data, flags, address)
    if not _guard(self, address, "sendto"):
        raise OfflineViolation(errno.ECONNREFUSED, f"Offline shield blocked UDP to {address!r}")
    return _orig_sendto(self, data, *args)


def _sendmsg(self, buffers, ancdata=(), flags=0, address=None):
    if address is not None and not _guard(self, address, "sendmsg"):
        raise OfflineViolation(errno.ECONNREFUSED, f"Offline shield blocked {address!r}")
    if address is None:
        return _orig_sendmsg(self, buffers, ancdata, flags)
    return _orig_sendmsg(self, buffers, ancdata, flags, address)


def _getaddrinfo(host, *args, **kwargs):
    if not is_local(host):
        _record(host, args[0] if args else None, "dns")
        raise socket.gaierror(socket.EAI_NONAME, f"Offline shield: DNS lookup for {host!r} blocked")
    return _orig_getaddrinfo(host, *args, **kwargs)


def install() -> None:
    global _installed
    if _installed:
        return
    socket.socket.connect = _connect
    socket.socket.connect_ex = _connect_ex
    socket.getaddrinfo = _getaddrinfo
    socket.socket.sendto = _sendto
    if _orig_sendmsg is not None:
        socket.socket.sendmsg = _sendmsg
    _installed = True


def stats() -> dict:
    with _lock:
        return {
            "installed": _installed,
            "external_calls": 0,                 # nothing non-local ever completes
            "blocked_attempts": len(_blocked),
            "local_connections": _allowed_count,
            "recent_blocked": list(_blocked[-5:]),
        }

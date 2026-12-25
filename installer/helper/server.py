"""The socket end of the helper: accept one connection at a time, check who is calling, answer one request.

The listening socket belongs to systemd (``pai-install-helper.socket`` creates it with its owner and mode), so the
helper never creates, re-owns or re-permissions a socket: it receives the descriptor (the ``LISTEN_FDS`` protocol) and
serves it. Every connection gets a short deadline, a request size limit, and a check of the caller's uid against the
accounts the helper was started for (the kernel reports it; the caller cannot lie about it). A caller that is not
allowed gets no answer at all.
"""

from __future__ import annotations

import contextlib
import logging
import socket
import struct
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from time import monotonic

from installer.helper.protocol import MAX_REQUEST_BYTES, Dispatcher
from installer.log import LOGGER_NAME

log = logging.getLogger(f"{LOGGER_NAME}.helper")

CLIENT_TIMEOUT_SECONDS = 5.0
LISTEN_FDS_START = 3  # sd_listen_fds(3): the first descriptor systemd passes
ROOT_UID = 0


class SocketActivationError(RuntimeError):
    """The process was not started by a socket unit, so there is nothing to listen on."""


def inherited_socket(environ: Mapping[str, str], pid: int) -> socket.socket:
    """The one listening socket systemd passed (``LISTEN_PID`` must be this process, ``LISTEN_FDS`` exactly 1)."""
    if environ.get("LISTEN_PID") != str(pid) or environ.get("LISTEN_FDS") != "1":
        raise SocketActivationError("not started by a socket unit: expected exactly one inherited socket")
    return socket.socket(fileno=LISTEN_FDS_START)


def kernel_reported_uid(connection: socket.socket) -> int | None:
    """The uid of the process on the other end, as the kernel recorded it when it connected; None if unavailable."""
    option = getattr(socket, "SO_PEERCRED", None)
    if option is None:
        return None
    try:
        _pid, uid, _gid = struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, option, struct.calcsize("3i")))
    except OSError:
        return None
    return uid


@dataclass(frozen=True)
class ConnectionPolicy:
    allowed_uids: frozenset[int]
    peer_uid: Callable[[socket.socket], int | None] = kernel_reported_uid

    def permits(self, connection: socket.socket) -> bool:
        uid = self.peer_uid(connection)
        return uid is not None and (uid == ROOT_UID or uid in self.allowed_uids)


def read_request(connection: socket.socket) -> bytes | None:
    """One line (without the newline), or None when the caller sent too much, too slowly, or nothing.

    The deadline is for the whole request. A deadline per read would let a caller that sends one byte now and then hold
    the only connection there is.
    """
    deadline = monotonic() + CLIENT_TIMEOUT_SECONDS
    buffer = bytearray()
    while len(buffer) <= MAX_REQUEST_BYTES:
        remaining = deadline - monotonic()
        if remaining <= 0:
            return None
        try:
            connection.settimeout(remaining)
            chunk = connection.recv(4096)
        except OSError:  # includes the deadline
            return None
        if not chunk:
            return bytes(buffer) if buffer else None
        buffer += chunk
        newline = buffer.find(b"\n")
        if newline >= 0:
            return bytes(buffer[:newline])
    return None


def serve_connection(connection: socket.socket, dispatcher: Dispatcher, policy: ConnectionPolicy) -> None:
    """Answer one connection, then close it. Never raises: one bad caller must not stop the service."""
    try:
        if not policy.permits(connection):
            log.warning("a connection from an account that is not allowed was dropped")
            return
        request = read_request(connection)
        if request is None:
            return
        answer = dispatcher.handle(request)
        connection.settimeout(CLIENT_TIMEOUT_SECONDS)
        connection.sendall(answer)
    except OSError as exc:
        log.info("a connection ended early: %s", type(exc).__name__)
    finally:
        with contextlib.suppress(OSError):
            connection.close()


def serve_forever(listener: socket.socket, dispatcher: Dispatcher, policy: ConnectionPolicy) -> None:
    """Accept connections one at a time until the process is stopped. One at a time on purpose: there is one user at one
    console, requests are quick, and a single thread cannot interleave two operations on the one installation."""
    while True:
        connection, _address = listener.accept()
        serve_connection(connection, dispatcher, policy)

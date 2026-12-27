"""The socket end of a helper: accept one connection at a time, check who is calling, answer one request.

The listening socket belongs to systemd (a socket unit creates it with its owner and mode), so a helper never creates,
re-owns or re-permissions one: it receives the descriptor (the ``LISTEN_FDS`` protocol) and serves it. Every connection
gets a short deadline, a request size limit, and a check of the caller's uid against the
accounts the helper was started for (the kernel reports it; the caller cannot lie about it). A caller that is not
allowed gets no answer at all.
"""

from __future__ import annotations

import contextlib
import os
import select
import signal
import socket
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from time import monotonic

from helper_service.protocol import Dispatcher

EXIT_OK = 0
EXIT_CONFIG = 78  # the arguments or the socket activation are wrong (sysexits.h EX_CONFIG)

MAX_REQUEST_BYTES = 16 * 1024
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
            chunk = connection.recv(MAX_REQUEST_BYTES + 1 - len(buffer))
        except OSError:  # includes the deadline
            return None
        if not chunk:
            return bytes(buffer) if buffer else None
        buffer += chunk
        newline = buffer.find(b"\n")
        if newline >= 0:
            return bytes(buffer[:newline])
    return None


def has_hung_up(connection: socket.socket) -> bool:
    """Whether nobody waits for an answer any more. Where the system cannot say so, somebody does."""
    if not hasattr(select, "poll"):
        return False
    watch = select.poll()
    watch.register(connection, 0)  # asked for nothing, it still reports when the other end is gone
    return bool(watch.poll(0))


def serve_connection(connection: socket.socket, dispatcher: Dispatcher, policy: ConnectionPolicy) -> None:
    """Answer one connection, then close it. Never raises: one bad caller must not stop the service."""
    try:
        if not policy.permits(connection):
            dispatcher.log.warning("a connection from an account that is not allowed was dropped")
            return
        request = read_request(connection)
        if request is None:
            return
        if has_hung_up(connection):  # it had to wait too long for its turn, and must not be surprised by it now
            dispatcher.log.info("a request was not carried out, because nobody waits for its answer any more")
            return
        answer = dispatcher.handle(request)
        connection.settimeout(CLIENT_TIMEOUT_SECONDS)
        connection.sendall(answer)
    except OSError as exc:
        dispatcher.log.info("a connection ended early: %s", type(exc).__name__)
    finally:
        with contextlib.suppress(OSError):
            connection.close()


def serve_forever(listener: socket.socket, dispatcher: Dispatcher, policy: ConnectionPolicy) -> None:
    """Accept connections one at a time until the process is stopped. One at a time on purpose: there is one user at one
    console, requests are quick, and a single thread cannot interleave two operations on the same thing."""
    while True:
        connection, _address = listener.accept()
        serve_connection(connection, dispatcher, policy)


# ---------------------------------------------------------------------------------------------- a helper's whole life
def _stop(_signum: int, _frame: object) -> None:
    raise SystemExit(EXIT_OK)


def _account_uid(name: str) -> int:
    import pwd  # not on every platform the tests run on, and only needed when a helper really starts

    return pwd.getpwnam(name).pw_uid


def resolve_uids(names: Sequence[str], lookup: Callable[[str], int] | None = None) -> frozenset[int]:
    """The uids of the named accounts. An account that does not exist is an error: a typo must not mean "nobody"."""
    find = lookup or _account_uid
    uids = set()
    for name in names:
        try:
            uids.add(find(name))
        except KeyError:
            raise ValueError(f"there is no account named {name!r}") from None
    return frozenset(uids)


def run_helper(
    dispatcher: Dispatcher,
    accounts: Sequence[str],
    *,
    environ: Mapping[str, str] | None = None,
    listener: socket.socket | None = None,
    serve: Callable[[socket.socket, Dispatcher, ConnectionPolicy], None] = serve_forever,
    lookup: Callable[[str], int] | None = None,
) -> int:
    """Answer the named accounts on the socket systemd passed in until a stop signal, and return the exit status.

    The keyword arguments are for tests: a fake environment, socket, serve loop and user lookup.
    """
    try:
        allowed = resolve_uids(accounts, lookup)
        sock = listener or inherited_socket(os.environ if environ is None else environ, os.getpid())
    except (ValueError, SocketActivationError) as exc:
        dispatcher.log.error("%s", exc)
        return EXIT_CONFIG
    signal.signal(signal.SIGTERM, _stop)
    dispatcher.log.info("ready")
    try:
        serve(sock, dispatcher, ConnectionPolicy(allowed))
    except SystemExit as stop:
        return int(stop.code or EXIT_OK)
    finally:
        sock.close()
    return EXIT_OK

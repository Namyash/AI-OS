"""The socket end: who may call, how much and how slowly, and that one bad caller does not stop the service."""

from __future__ import annotations

import json
import os
import socket
import threading
from pathlib import Path

import pytest

from installer.helper import server
from installer.helper.protocol import MAX_REQUEST_BYTES, Dispatcher
from installer.helper.server import (
    ConnectionPolicy,
    SocketActivationError,
    inherited_socket,
    kernel_reported_uid,
    serve_connection,
)
from installer.tests.helper_support import make_job

ALLOWED_UID = 4242
needs_unix_sockets = pytest.mark.skipif(
    not hasattr(socket, "AF_UNIX") or not hasattr(socket, "SO_PEERCRED"),
    reason="Unix sockets and SO_PEERCRED: Linux only",
)


def policy_for(uid: int | None, allowed: frozenset[int] = frozenset({ALLOWED_UID})) -> ConnectionPolicy:
    return ConnectionPolicy(allowed, peer_uid=lambda _connection: uid)


def exchange(request: bytes | None, policy: ConnectionPolicy, *, half_close: bool = False) -> bytes:
    """Play one client against ``serve_connection``: send ``request``, let the server answer, return what came back."""
    dispatcher = Dispatcher(make_job()[0])
    client, served = socket.socketpair()
    try:
        client.settimeout(5)
        if request is not None:
            client.sendall(request)
        if half_close:
            client.shutdown(socket.SHUT_WR)
        serve_connection(served, dispatcher, policy)
        assert served.fileno() == -1, "the server closes every connection"
        try:
            return client.recv(65536)
        except ConnectionResetError:  # Windows emulates socketpair with TCP: closing with unread input resets the peer
            return b""
    finally:
        client.close()


def test_an_allowed_account_gets_exactly_one_answer_line() -> None:
    reply = exchange(b'{"op": "state"}\n', policy_for(ALLOWED_UID))
    assert json.loads(reply)["result"]["phase"] == "idle" and reply.count(b"\n") == 1


def test_root_is_allowed_whatever_accounts_were_named() -> None:
    assert exchange(b'{"op": "state"}\n', policy_for(0, frozenset())) != b""


@pytest.mark.parametrize("uid", [1000, 1, 65534, None])
def test_any_other_account_gets_no_answer_at_all(uid: int | None) -> None:
    assert exchange(b'{"op": "state"}\n', policy_for(uid)) == b""


def test_a_caller_that_sends_nothing_gets_no_answer() -> None:
    assert exchange(None, policy_for(ALLOWED_UID), half_close=True) == b""


def test_a_request_without_a_newline_is_answered_at_end_of_stream() -> None:
    assert json.loads(exchange(b'{"op": "state"}', policy_for(ALLOWED_UID), half_close=True))["ok"] is True


def test_a_request_that_never_ends_is_dropped_at_the_size_limit() -> None:
    assert exchange(b"x" * (MAX_REQUEST_BYTES + 4096), policy_for(ALLOWED_UID)) == b""


def test_a_caller_that_stops_sending_is_dropped_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "CLIENT_TIMEOUT_SECONDS", 0.1)
    assert exchange(b'{"op": "sta', policy_for(ALLOWED_UID)) == b""


def test_a_malformed_request_is_answered_with_an_error_not_dropped() -> None:
    reply = json.loads(exchange(b"garbage\n", policy_for(ALLOWED_UID)))
    assert reply["ok"] is False and reply["error"]["code"] == "bad-request"


def test_a_caller_that_vanishes_before_the_answer_does_not_raise() -> None:
    class Vanishing:
        closed = False

        def settimeout(self, _seconds: float) -> None: ...

        def recv(self, _size: int) -> bytes:
            return b'{"op": "state"}\n'

        def sendall(self, _data: bytes) -> None:
            raise BrokenPipeError

        def close(self) -> None:
            self.closed = True

    connection = Vanishing()
    serve_connection(connection, Dispatcher(make_job()[0]), policy_for(ALLOWED_UID))  # type: ignore[arg-type]
    assert connection.closed


# ------------------------------------------------------------------------------------------------ systemd's socket
def test_the_socket_systemd_passes_is_used_only_when_it_is_for_this_process_and_exactly_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[int] = []
    monkeypatch.setattr(server.socket, "socket", lambda fileno: seen.append(fileno) or "the socket")
    pid = os.getpid()
    assert inherited_socket({"LISTEN_PID": str(pid), "LISTEN_FDS": "1"}, pid) == "the socket"
    assert seen == [3]


@pytest.mark.parametrize(
    "environment",
    [
        {},
        {"LISTEN_FDS": "1"},
        {"LISTEN_PID": "1", "LISTEN_FDS": "1"},  # meant for another process
        {"LISTEN_PID": "99", "LISTEN_FDS": "0"},
        {"LISTEN_PID": "99", "LISTEN_FDS": "2"},
        {"LISTEN_PID": "99", "LISTEN_FDS": "one"},
    ],
)
def test_a_start_that_is_not_socket_activation_is_refused(environment: dict[str, str]) -> None:
    with pytest.raises(SocketActivationError):
        inherited_socket(environment, 99)


# ------------------------------------------------------------------------------------------------ the real kernel
@needs_unix_sockets
def test_the_kernel_reports_the_uid_of_the_process_on_the_other_end() -> None:
    first, second = socket.socketpair(socket.AF_UNIX)
    try:
        assert kernel_reported_uid(first) == os.getuid() == kernel_reported_uid(second)
    finally:
        first.close()
        second.close()


@needs_unix_sockets
def test_a_real_unix_socket_round_trip(tmp_path: Path) -> None:
    path = str(tmp_path / "helper.sock")
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(path)
    listener.listen(1)
    dispatcher = Dispatcher(make_job()[0])

    def serve_one() -> None:
        connection, _ = listener.accept()
        serve_connection(connection, dispatcher, ConnectionPolicy(frozenset({os.getuid()})))

    thread = threading.Thread(target=serve_one, daemon=True)
    thread.start()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(5)
        client.connect(path)
        client.sendall(b'{"op": "disks"}\n')
        reply = json.loads(client.makefile("rb").readline())
    thread.join(5)
    listener.close()
    assert reply["ok"] is True and reply["result"]["disks"]

"""The socket client: what an answer must look like, and how each way of not getting one is told apart."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from backend.core import helper
from backend.core.helper import (
    MAX_ANSWER_BYTES,
    HelperAbsent,
    HelperRefusal,
    HelperUnreachable,
    SocketHelper,
    _interpret,
)

HANG_TIMEOUT = 30.0  # seconds to wait for what must come: only a test that hangs takes this long
needs_unix_sockets = pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="Unix sockets: Linux only")


def line(document: object) -> bytes:
    return json.dumps(document).encode()


# ------------------------------------------------------------------------------------------------ reading an answer
def test_a_good_answer_is_its_result() -> None:
    assert _interpret(line({"ok": True, "result": {"phase": "idle"}})) == {"phase": "idle"}


def test_a_refusal_carries_code_message_and_reason() -> None:
    with pytest.raises(HelperRefusal) as caught:
        _interpret(line({"ok": False, "error": {"code": "refused", "message": "no", "reason": "live-medium"}}))
    assert (caught.value.code, caught.value.message, caught.value.reason) == ("refused", "no", "live-medium")


def test_a_refusal_without_message_or_reason_is_still_a_refusal() -> None:
    with pytest.raises(HelperRefusal) as caught:
        _interpret(line({"ok": False, "error": {"code": "internal"}}))
    assert (caught.value.message, caught.value.reason) == ("", None)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not json",
        b"\xff",
        line([]),
        line("ok"),
        line({}),
        line({"ok": "yes", "result": {}}),
        line({"ok": 1, "result": {}}),
        line({"ok": True}),
        line({"ok": True, "result": []}),
        line({"ok": False}),
        line({"ok": False, "error": "no"}),
        line({"ok": False, "error": {"message": "no"}}),
        line({"ok": False, "error": {"code": 5}}),
        b"[" * 100_000,
    ],
)
def test_anything_that_is_not_an_answer_is_unreachable_never_a_result(raw: bytes) -> None:
    with pytest.raises(HelperUnreachable):
        _interpret(raw)


# ------------------------------------------------------------------------------------------------ the wire
def test_the_request_is_one_json_line_with_the_operation_first(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[bytes] = []
    monkeypatch.setattr(
        SocketHelper,
        "_exchange",
        lambda _self, request: sent.append(request) or line({"ok": True, "result": {}}),
    )
    SocketHelper(Path("/run/x.sock")).call("start", disk="sda", size_bytes=5)
    assert sent == [b'{"op":"start","disk":"sda","size_bytes":5}\n']


def serve_once(path: Path, behave: Callable[[socket.socket], None]) -> threading.Thread:
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(1)

    def run() -> None:
        connection, _ = listener.accept()
        with connection:
            behave(connection)
        listener.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def reply_with(payload: bytes) -> Callable[[socket.socket], None]:
    def behave(connection: socket.socket) -> None:
        connection.recv(65536)
        connection.sendall(payload)

    return behave


@needs_unix_sockets
def test_a_round_trip_over_a_real_unix_socket(tmp_path: Path) -> None:
    received: list[bytes] = []

    def behave(connection: socket.socket) -> None:
        received.append(connection.recv(65536))
        connection.sendall(line({"ok": True, "result": {"phase": "idle"}}) + b"\n")

    thread = serve_once(tmp_path / "h.sock", behave)
    assert SocketHelper(tmp_path / "h.sock", timeout=HANG_TIMEOUT).call("state") == {"phase": "idle"}
    thread.join(HANG_TIMEOUT)
    assert received == [b'{"op":"state"}\n']


@needs_unix_sockets
def test_a_missing_socket_file_means_this_is_not_a_live_session(tmp_path: Path) -> None:
    with pytest.raises(HelperAbsent):
        SocketHelper(tmp_path / "nothing-here.sock", timeout=1).call("state")


@needs_unix_sockets
def test_a_socket_nobody_listens_on_is_unreachable_not_absent(tmp_path: Path) -> None:
    dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    dead.bind(str(tmp_path / "dead.sock"))  # bound, never listening: connecting is refused
    try:
        with pytest.raises(HelperUnreachable):
            SocketHelper(tmp_path / "dead.sock", timeout=1).call("state")
    finally:
        dead.close()


@needs_unix_sockets
def test_a_helper_that_closes_without_answering_is_unreachable(tmp_path: Path) -> None:
    thread = serve_once(tmp_path / "h.sock", lambda connection: connection.recv(65536))
    with pytest.raises(HelperUnreachable):
        SocketHelper(tmp_path / "h.sock", timeout=HANG_TIMEOUT).call("state")
    thread.join(HANG_TIMEOUT)


@needs_unix_sockets
def test_a_helper_that_never_answers_is_given_up_on_at_the_deadline(tmp_path: Path) -> None:
    release = threading.Event()
    thread = serve_once(tmp_path / "h.sock", lambda connection: (connection.recv(65536), release.wait(5)))
    with pytest.raises(HelperUnreachable):
        SocketHelper(tmp_path / "h.sock", timeout=0.2).call("state")
    release.set()
    thread.join(HANG_TIMEOUT)


@needs_unix_sockets
def test_a_helper_that_answers_a_little_at_a_time_is_given_up_on_at_the_same_deadline(tmp_path: Path) -> None:
    stop = threading.Event()

    def drip(connection: socket.socket) -> None:
        connection.recv(65536)
        while not stop.wait(0.05):
            try:
                connection.sendall(b"x")
            except OSError:
                return

    outcomes: list[str] = []

    def ask() -> None:
        try:
            SocketHelper(tmp_path / "h.sock", timeout=0.3).call("state")
        except HelperUnreachable:
            outcomes.append("given up")

    thread = serve_once(tmp_path / "h.sock", drip)
    caller = threading.Thread(target=ask, daemon=True)
    caller.start()
    caller.join(HANG_TIMEOUT)  # in a thread, so that a deadline that never comes fails this test and does not hang it
    try:
        assert outcomes == ["given up"]
    finally:
        stop.set()
        thread.join(HANG_TIMEOUT)


@needs_unix_sockets
def test_an_answer_of_unbounded_length_is_cut_off_and_refused(tmp_path: Path) -> None:
    thread = serve_once(tmp_path / "h.sock", reply_with(b"x" * (MAX_ANSWER_BYTES + 70_000)))
    with pytest.raises(HelperUnreachable):
        SocketHelper(tmp_path / "h.sock", timeout=HANG_TIMEOUT).call("state")
    thread.join(HANG_TIMEOUT)


def test_an_answer_without_end_is_not_waited_for() -> None:
    class Endless:
        calls = 0

        def settimeout(self, _seconds: float) -> None:
            pass

        def recv(self, size: int) -> bytes:
            self.calls += 1
            assert self.calls < 100, "it goes on reading"
            return b"x" * size

    connection: Any = Endless()
    assert len(helper._read_line(connection, deadline=time.monotonic() + HANG_TIMEOUT)) < 2 * MAX_ANSWER_BYTES


def test_the_deadline_has_passed_even_if_more_of_the_answer_is_waiting() -> None:
    reader, writer = socket.socketpair()
    try:
        writer.sendall(b'{"ok": true')
        with pytest.raises(TimeoutError):
            helper._read_line(reader, deadline=time.monotonic() - 1)
    finally:
        reader.close()
        writer.close()


def test_a_platform_without_unix_sockets_has_no_helper(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delattr(helper.socket, "AF_UNIX", raising=False)
    with pytest.raises(HelperAbsent):
        SocketHelper(tmp_path / "h.sock").call("state")


def test_an_error_never_repeats_the_request(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    secret = "do-not-repeat-this-passphrase"  # noqa: S105 - a test value
    monkeypatch.setattr(SocketHelper, "_exchange", lambda _self, _request: b"garbage")
    with pytest.raises(HelperUnreachable) as caught:
        SocketHelper(tmp_path / "h.sock").call("start", passphrase=secret)
    assert secret not in repr(caught.value) and secret not in str(caught.value)
    assert secret not in repr(caught.value.__context__)

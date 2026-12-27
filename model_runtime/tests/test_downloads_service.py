"""What the backend may ask the download service for, how it is started, and that it ends by itself."""

from __future__ import annotations

import logging
import runpy
import socket
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from helper_service import errors
from helper_service.protocol import Dispatcher
from helper_service.server import ConnectionPolicy
from helper_service.tests.support import answer, request
from model_runtime.downloads import service
from model_runtime.downloads.downloader import Downloader
from model_runtime.downloads.hub import Hub
from model_runtime.downloads.service import EXIT_REFUSED_ROOT, main, operations, serve_while_needed
from model_runtime.downloads.state import DOWNLOADING, RECEIVED, State, read_state, write_state
from model_runtime.tests.downloads_support import LOG, REPOSITORY, TOY, Computer, finished
from model_runtime.tests.made_up_hub import CONTENT, QUESTION


@pytest.fixture
def computer(tmp_path: Path) -> Iterator[Computer]:
    computer = Computer(tmp_path)
    yield computer
    computer.hub.close()


@pytest.fixture
def downloader(computer: Computer) -> Downloader:
    return computer.downloader()


@pytest.fixture
def helper(computer: Computer, downloader: Downloader) -> Dispatcher:
    return Dispatcher(operations(Hub(computer.internet), downloader), LOG)


def result(helper: Dispatcher, op: str, **fields: Any) -> Any:
    reply = answer(helper, request(op, **fields))
    assert reply["ok"] is True, reply
    return reply["result"]


def refused(helper: Dispatcher, op: str, **fields: Any) -> tuple[str, str | None]:
    error = answer(helper, request(op, **fields))["error"]
    return error["code"], error.get("reason")


# ---------------------------------------------------------------------------------------------- what it can be asked
def test_the_way_from_a_word_to_a_file(computer: Computer, downloader: Downloader, helper: Dispatcher) -> None:
    computer.publish()
    (found,) = result(helper, "search", words="toy")["repositories"]
    files = result(helper, "files", repository=found["id"])
    (file,) = files["files"]
    begun = result(helper, "start", repository=files["repository"], revision=files["revision"], **file)
    assert begun["phase"] in {DOWNLOADING, RECEIVED} and set(begun) == set(asdict(State()))
    assert finished(downloader).phase == RECEIVED and (computer.waiting / "toy.gguf").read_bytes() == TOY
    assert result(helper, "cancel")["phase"] == "stopped" and computer.here() == {}


def test_it_does_four_things_and_nothing_else(helper: Dispatcher) -> None:
    assert set(helper._operations) == {"search", "files", "start", "cancel"}


def test_why_the_hub_cannot_be_asked_is_passed_on(computer: Computer, helper: Dispatcher) -> None:
    assert refused(helper, "files", repository="nobody/nothing") == (errors.REFUSED, "not-found")
    computer.addresses.clear()
    assert refused(helper, "search", words="toy") == (errors.REFUSED, "no-connection")


def test_what_somebody_searches_for_is_not_in_the_log(
    computer: Computer, helper: Dispatcher, caplog: pytest.LogCaptureFixture
) -> None:
    computer.hub.next[QUESTION] = [computer.hub.tell, lambda request: request.say(500)]
    with caplog.at_level(logging.DEBUG):
        result(helper, "search", words="a-very-private-word")
        refused(helper, "search", words="a-very-private-word")
    assert "operation search done" in caplog.text and "private" not in caplog.text


GOOD = {"repository": REPOSITORY, "revision": "0" * 40, "file": "toy.gguf", "size_bytes": 5, "sha256": "ab" * 32}


@pytest.mark.parametrize(
    ("op", "fields"),
    [
        ("search", {"words": 7}),
        ("search", {"words": "x" * 401}),
        ("search", {}),
        ("files", {"repository": "../../etc"}),
        ("files", {"repository": "a/b?x=y"}),
        ("files", {"repository": ""}),
        ("start", {**GOOD, "repository": "a/../b"}),
        ("start", {**GOOD, "revision": "main"}),
        ("start", {**GOOD, "revision": "../" + "0" * 37}),
        ("start", {**GOOD, "file": "../../etc/passwd"}),
        ("start", {**GOOD, "file": "/etc/x.gguf"}),
        ("start", {**GOOD, "size_bytes": 0}),
        ("start", {**GOOD, "size_bytes": "5"}),
        ("start", {**GOOD, "sha256": "../secret"}),
        ("start", {**GOOD, "sha256": "ab" * 31}),
        ("start", {key: value for key, value in GOOD.items() if key != "sha256"}),
        ("start", {**GOOD, "url": "https://example.org"}),
        ("cancel", {"file": "toy.gguf"}),
    ],
)
def test_the_fields_are_checked_before_anybody_is_asked(
    computer: Computer, helper: Dispatcher, op: str, fields: dict[str, Any]
) -> None:
    assert refused(helper, op, **fields) == (errors.BAD_REQUEST, None)
    assert computer.hub.asked == [] and computer.here() == {}


# ---------------------------------------------------------------------------------------------- it ends by itself
class Knocking:
    """A listener at which somebody knocks at these moments, in seconds after the start."""

    def __init__(self, *moments: float) -> None:
        self.began, self.moments = time.monotonic(), list(moments)

    def settimeout(self, seconds: float) -> None:
        self.seconds = seconds

    def accept(self) -> tuple[Any, None]:
        if self.moments and time.monotonic() - self.began >= self.moments[0]:
            self.moments.pop(0)
            return object(), None
        time.sleep(0.01)
        raise TimeoutError


def lifetime(monkeypatch: pytest.MonkeyPatch, busy: Any, *moments: float) -> tuple[float, int]:
    served: list[Any] = []
    monkeypatch.setattr(service, "serve_connection", lambda connection, *_: served.append(connection))
    listener: Any = Knocking(*moments)
    serve_while_needed(busy, quiet=0.3)(listener, Dispatcher({}, LOG), ConnectionPolicy(frozenset()))
    return time.monotonic() - listener.began, len(served)


def test_it_ends_when_nobody_has_asked_for_a_while(monkeypatch: pytest.MonkeyPatch) -> None:
    seconds, served = lifetime(monkeypatch, lambda: False)
    assert 0.3 <= seconds < 2 and served == 0
    seconds, served = lifetime(monkeypatch, lambda: False, 0.1, 0.35)
    assert 0.65 <= seconds < 3 and served == 2, "every question puts the end off"


def test_it_does_not_end_while_something_comes_in(monkeypatch: pytest.MonkeyPatch) -> None:
    began = time.monotonic()
    seconds, _ = lifetime(monkeypatch, lambda: time.monotonic() - began < 0.8)
    assert 0.8 <= seconds < 3


def test_a_few_seconds_are_a_few_seconds() -> None:
    assert 2 <= service.QUIET <= 15 and service.LOOK_AROUND < service.QUIET


# ---------------------------------------------------------------------------------------------- the start
@pytest.fixture
def folders(computer: Computer, monkeypatch: pytest.MonkeyPatch) -> Computer:
    monkeypatch.setattr(service, "WAITING_DIR", computer.waiting)
    monkeypatch.setattr(service, "STATE_DIR", computer.notes)
    monkeypatch.setattr(service, "Internet", lambda: computer.internet)
    return computer


class Listener:
    def close(self) -> None: ...


def test_it_serves_the_accounts_it_is_started_for(folders: Computer) -> None:
    seen: list[Any] = []

    def serve(_listener: Any, dispatcher: Dispatcher, policy: Any) -> None:
        seen.append((set(dispatcher._operations), policy.allowed_uids))

    arguments: Any = {"listener": Listener(), "serve": serve, "lookup": lambda _name: 989}
    assert main(["--allow-user", "pai"], geteuid=lambda: 984, **arguments) == 0
    assert seen == [({"search", "files", "start", "cancel"}, frozenset({989}))]


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="needs the kind of socket that systemd passes in")
def test_a_whole_life_from_the_first_request_to_the_end(
    folders: Computer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over a real socket: it answers, goes on fetching when nobody asks any more, and ends when all is here."""
    monkeypatch.setattr(service, "QUIET", 0.3)
    go_on, wanted = threading.Event(), folders.publish()
    folders.hub.next[CONTENT] = [folders.hub.wait_after(len(TOY) // 2, go_on)]
    path = str(tmp_path / "asking")
    ended: list[int] = []
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(path)
        listener.listen()
        how: Any = {"listener": listener, "lookup": lambda _name: 0, "geteuid": lambda: 984}
        monkeypatch.setattr("helper_service.server.signal.signal", lambda *_: None)  # only the main thread may
        monkeypatch.setattr(ConnectionPolicy, "permits", lambda *_: True)
        alive = threading.Thread(target=lambda: ended.append(main(["--allow-user", "pai"], **how)))
        alive.start()
        with socket.socket(socket.AF_UNIX) as client:
            client.connect(path)
            client.sendall(request("start", **asdict(wanted)) + b"\n")
            assert b'"downloading"' in client.makefile("rb").readline()
        time.sleep(1.5)
        assert alive.is_alive(), "nobody asks, but half of the file is still missing"
        go_on.set()
        alive.join(20)
    assert ended == [0] and read_state(folders.notes).phase == RECEIVED


def test_when_it_is_told_to_end_what_has_come_in_is_noted(folders: Computer) -> None:
    never, wanted = threading.Event(), folders.publish()
    folders.hub.next[CONTENT] = [folders.hub.wait_after(len(TOY) // 2, never)]

    def serve(_listener: Any, dispatcher: Dispatcher, _policy: Any) -> None:
        assert result(dispatcher, "start", **asdict(wanted))["phase"] == DOWNLOADING
        raise SystemExit(0)  # as the signal does it

    arguments: Any = {"listener": Listener(), "serve": serve, "lookup": lambda _name: 989}
    assert main(["--allow-user", "pai"], geteuid=lambda: 984, **arguments) == 0
    assert (read_state(folders.notes).phase, read_state(folders.notes).reason) == ("failed", "no-connection")
    never.set()


def test_a_note_from_before_a_crash_is_put_right_with_the_next_start(folders: Computer) -> None:
    write_state(folders.notes, State(DOWNLOADING, REPOSITORY, "toy.gguf", 9, 4), lasting=False)
    arguments: Any = {"listener": Listener(), "serve": lambda *_: None, "lookup": lambda _name: 989}
    assert main(["--allow-user", "pai"], geteuid=lambda: 984, **arguments) == 0
    assert read_state(folders.notes).phase == "failed"


def test_it_refuses_the_rights_of_root(caplog: pytest.LogCaptureFixture) -> None:
    assert main(["--allow-user", "pai"], geteuid=lambda: 0) == EXIT_REFUSED_ROOT
    assert "no use for the rights of root" in caplog.text


def test_it_can_be_started_as_a_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["model_runtime.downloads"])
    with pytest.raises(SystemExit) as ended:
        runpy.run_module("model_runtime.downloads", run_name="__main__")
    assert ended.value.code == 2, "it says that it has to know whom to answer"

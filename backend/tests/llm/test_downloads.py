"""What the backend says about a download, and that a finished one comes to the model store whatever happens."""

from __future__ import annotations

import itertools
import logging
import os
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from backend.core.helper import HelperAbsent, HelperRefusal, HelperUnreachable
from backend.llm import downloads as module
from backend.llm.downloads import Downloads
from backend.tests.api.support import FakeHelper
from model_runtime.downloads.state import (
    DOWNLOADING,
    FAILED,
    IDLE,
    RECEIVED,
    STATE,
    STOPPED,
    State,
    write_state,
)
from model_runtime.manager.machine import Machine, MachineError
from model_runtime.store.folder import KEPT_FREE

GIB = 1024**3
SUM = "ab" * 32
FINISHED = State(RECEIVED, "a/b", "Q4/Toy.gguf", 9, 9, None, "", "Toy.gguf", SUM)
RUNNING = State(DOWNLOADING, "a/b", "Q4/Toy.gguf", 9, 4, sha256=SUM)
BROKEN = replace(RUNNING, phase=FAILED, reason="no-connection", message="It broke.")
GONE = HelperRefusal("refused", "The download is not there any more.", "changed")
STORE_IDLE, STORE_COPYING = {"phase": "idle"}, {"phase": "copying"}


class House:
    def __init__(self, base: Path) -> None:
        self.note, self.models = base / "note", base / "models"
        self.note.mkdir()
        self.models.mkdir()
        self.store = FakeHelper({"state": STORE_IDLE, "take": STORE_COPYING})
        self.machine: Any = Machine(8 * GIB, 5 * GIB, 4, 3, ())
        self._writes = 0
        self.downloads = self.started()

    def started(self) -> Downloads:
        """The backend after a start."""

        def machine() -> Machine:
            if isinstance(self.machine, Exception):
                raise self.machine
            return self.machine

        return Downloads(self.note, self.models, self.store, machine)

    def noted(self, state: State) -> None:
        """The service writes this down, a moment after what it wrote before."""
        write_state(self.note, state, lasting=False)
        self._writes += 1
        os.utime(self.note / STATE, ns=(self._writes * 10**9, self._writes * 10**9))

    def takes(self) -> list[dict[str, object]]:
        """What the store was told to take."""
        return [fields for op, fields in self.store.calls if op == "take"]


@pytest.fixture
def house(tmp_path: Path) -> House:
    return House(tmp_path)


@pytest.fixture(autouse=True)
def the_service_is_at_work(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whether it is can only be seen on Linux; model_runtime/tests/test_downloads_folder.py looks at that."""
    monkeypatch.setattr("model_runtime.downloads.state._is_running", lambda _folder: True)


# ---------------------------------------------------------------------------------------------- how far it is
def test_how_far_it_is_comes_from_the_note_and_nobody_is_asked(house: House) -> None:
    assert house.downloads.state() == State()
    for state in (RUNNING, BROKEN, FINISHED, replace(RUNNING, phase=STOPPED), State()):
        house.noted(state)
        assert house.downloads.state() == state
    assert house.store.calls == []


@pytest.mark.parametrize(
    ("state", "something"),
    [
        (State(), False),
        (replace(RUNNING, phase=STOPPED), False),
        (replace(BROKEN, reason="checksum"), False),
        (BROKEN, True),
        (RUNNING, True),
        (FINISHED, True),
    ],
    ids=lambda value: f"{value.phase} {value.reason}" if isinstance(value, State) else "",
)
def test_whether_there_is_something_to_stop(house: House, state: State, something: bool) -> None:
    house.noted(state)
    assert house.downloads.has_something_to_stop() is something


def test_a_note_that_changes_all_the_time_does_not_keep_us_busy(house: House, monkeypatch: pytest.MonkeyPatch) -> None:
    """The service that writes it talks to strangers. One that was taken over must not stop the backend."""
    changes = itertools.count()
    monkeypatch.setattr(house.downloads, "_mark", lambda: next(changes))
    house.noted(RUNNING)
    assert house.downloads.state() == RUNNING and next(changes) < 50


# ---------------------------------------------------------------------------------------------- to the store
def test_a_finished_download_is_given_to_the_store_and_then_asked_about_until_it_is_gone(house: House) -> None:
    house.downloads.hand_over()
    for state in (RUNNING, BROKEN):
        house.noted(state)
        house.downloads.hand_over()
    assert house.store.calls == [], "nothing is finished yet"

    house.noted(FINISHED)
    house.downloads.hand_over()
    assert house.takes() == [{"file": "Toy.gguf", "sha256": SUM}]
    house.store.answers["state"] = STORE_COPYING
    house.downloads.hand_over()
    assert len(house.takes()) == 1, "it is busy with it"
    house.store.answers.update(state={"phase": "done"}, take=GONE)
    house.downloads.hand_over()
    assert len(house.takes()) == 2 and house.downloads.state() == FINISHED
    assert not house.downloads.has_something_to_stop(), "the store has it now"
    calls = len(house.store.calls)
    house.downloads.hand_over()
    assert len(house.store.calls) == calls, "and that was the last word about it"


def test_when_the_store_was_interrupted_it_gets_it_again(house: House) -> None:
    house.noted(FINISHED)
    house.downloads.hand_over()
    house.downloads.hand_over()  # it does not copy any more, and the file is still there
    assert house.takes() == [{"file": "Toy.gguf", "sha256": SUM}] * 2


def test_one_that_was_finished_while_the_backend_did_not_run_is_given_to_the_store(house: House) -> None:
    house.noted(FINISHED)
    after = house.started()
    after.hand_over()
    assert house.takes() == [{"file": "Toy.gguf", "sha256": SUM}] and after.state() == FINISHED


def test_one_that_was_taken_before_the_backend_started_is_no_news(house: House) -> None:
    house.noted(FINISHED)
    house.store.answers["take"] = GONE
    after = house.started()
    after.hand_over()
    assert after.state() == State() and not after.has_something_to_stop()


def test_what_the_store_has_against_it_is_told_instead(house: House) -> None:
    house.noted(FINISHED)
    house.store.answers["take"] = HelperRefusal("refused", "This is not a model file (GGUF).", "not-a-model")
    house.downloads.hand_over()
    end = house.downloads.state()
    assert (end.phase, end.reason, end.message) == (FAILED, "not-a-model", "This is not a model file (GGUF).")
    assert (end.file, end.path, end.received_bytes) == ("Q4/Toy.gguf", None, 0)
    house.downloads.hand_over()
    assert len(house.takes()) == 1 and not house.downloads.has_something_to_stop(), "the store has deleted it"

    house.noted(replace(FINISHED, file="another.gguf", path="another.gguf"))
    assert house.downloads.state().phase == RECEIVED, "that was about the one before"
    house.store.answers["take"] = STORE_COPYING
    house.downloads.hand_over()
    assert house.takes()[-1]["file"] == "another.gguf"


def test_the_same_file_fetched_a_second_time_is_given_to_the_store_again(house: House) -> None:
    for _ in range(2):
        house.noted(FINISHED)
        house.store.answers["take"] = STORE_COPYING
        house.downloads.hand_over()
        house.store.answers["take"] = GONE
        house.downloads.hand_over()
    assert len(house.takes()) == 4


def test_a_store_that_is_busy_gets_it_later(house: House) -> None:
    house.noted(FINISHED)
    house.store.answers["state"] = STORE_COPYING
    house.downloads.hand_over()
    assert house.takes() == []
    house.store.answers.update(state=STORE_IDLE, take=HelperRefusal("wrong-phase", "a model is being brought in"))
    house.downloads.hand_over()
    house.store.answers["take"] = STORE_COPYING
    house.downloads.hand_over()
    assert len(house.takes()) == 2 and house.downloads.state() == FINISHED


@pytest.mark.parametrize(
    "trouble", [HelperAbsent(), HelperUnreachable(), HelperRefusal("internal", "x"), HelperRefusal("unavailable", "x")]
)
def test_a_store_that_does_not_answer_is_asked_again_but_not_all_the_time(
    house: House, monkeypatch: pytest.MonkeyPatch, trouble: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    now = [100.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    house.noted(FINISHED)
    house.store.answers["take"] = trouble
    with caplog.at_level(logging.ERROR):
        for _ in range(5):
            house.downloads.hand_over()
    assert len(house.takes()) == 1 and len(caplog.records) == 1
    assert house.downloads.state() == FINISHED, "it is safe where it is"
    now[0] += module.TRY_AGAIN
    house.store.answers["take"] = STORE_COPYING
    house.downloads.hand_over()
    assert len(house.takes()) == 2


def test_it_looks_by_itself_and_a_mistake_is_not_the_end_of_it(
    house: House, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(module, "LOOK_EVERY", 0.02)
    house.store.answers["state"] = KeyError("a mistake of ours")
    house.noted(FINISHED)
    house.downloads.begin()
    deadline = time.monotonic() + 20
    while "could not be handed over" not in caplog.text:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    house.store.answers["state"] = STORE_IDLE
    while not house.takes():
        assert time.monotonic() < deadline
        time.sleep(0.01)
    house.downloads.end()
    while any(thread.name == "hand-over" for thread in threading.enumerate()):
        assert time.monotonic() < deadline, "it goes on after its end"
        time.sleep(0.01)


# ---------------------------------------------------------------------------------------------- before it begins
def test_a_file_whose_name_is_taken_is_not_fetched(house: House) -> None:
    (house.models / "Toy.gguf").write_bytes(b"x")
    assert house.downloads.judge("Q4/Toy.gguf", 5) == ("already-there", "A model with this file name is here already.")
    assert house.downloads.judge("Q4/Toy-2.gguf", 5)[0] is None


def test_what_the_name_and_the_size_say_is_what_the_service_would_say(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    disk = type("Disk", (), {"free": KEPT_FREE + 100})
    monkeypatch.setattr(module.shutil, "disk_usage", lambda _path: disk)
    assert house.downloads.judge("a-00001-of-00002.gguf", 5)[0] == "one-part"
    assert house.downloads.judge("mmproj-a.gguf", 5)[0] == "other-kind"
    assert house.downloads.judge("a.gguf", 51)[0] == "no-room"
    assert house.downloads.judge("a.gguf", 50)[0] is None


def test_when_the_disk_does_not_say_how_much_is_free_the_service_decides(house: House) -> None:
    house.models.rmdir()
    assert house.downloads.judge("a.gguf", 5)[0] is None


@pytest.mark.parametrize(
    ("size", "words"),
    [
        (4 * GIB, "should fit: its file has 4.0 GiB, and 5.0 GiB of memory are free."),
        (4 * GIB + 1, "may be too large"),
        (5 * GIB, "may be too large, because it needs more than its size: its file has 5.0 GiB"),
        (5 * GIB + 1, "is too large for this computer"),
    ],
)
def test_the_size_is_compared_with_the_free_memory(
    house: House, monkeypatch: pytest.MonkeyPatch, size: int, words: str
) -> None:
    monkeypatch.setattr(module.shutil, "disk_usage", lambda _path: type("Disk", (), {"free": 1000 * GIB}))
    reason, message = house.downloads.judge("a.gguf", size)
    assert reason is None and words in message, "a model that is too large can be fetched all the same"


def test_a_computer_that_does_not_say_what_it_has_is_no_obstacle(house: House) -> None:
    house.machine = MachineError("x")
    assert house.downloads.judge("a.gguf", 5) == (None, "")


def test_nothing_is_known_before_the_first_download(house: House) -> None:
    assert house.downloads.state().phase == IDLE and not house.downloads.has_something_to_stop()

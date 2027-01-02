"""The waiting folder, the note of how far it is, and what can be said about a file from its name and size."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import pytest

from model_runtime.downloads import folder as module
from model_runtime.downloads.folder import PART, Part, WaitingFolder
from model_runtime.downloads.internet import NO_CONNECTION, Stopped
from model_runtime.downloads.rules import GIB, objection
from model_runtime.downloads.state import (
    DOWNLOADING,
    FAILED,
    INTERRUPTED,
    PHASES,
    RECEIVED,
    RUNNING,
    STATE,
    Running,
    State,
    interrupted,
    read_state,
    seen_from_outside,
    write_state,
)
from model_runtime.store.folder import KEPT_FREE

SUM, OTHER = "ab" * 32, "cd" * 32
on_linux = pytest.mark.skipif(os.name != "posix", reason="the rights of files, links and locks as Linux has them")


# ---------------------------------------------------------------------------------------------- a part of a file
def test_the_checksum_is_that_of_everything_however_it_came() -> None:
    whole = bytes(range(256)) * 100
    part = Part(io.BytesIO(whole[:1000] + b"what was here before"))
    part.read_again(1000, lambda: None)
    assert part.size == 1000 and part.checksum == hashlib.sha256(whole[:1000]).hexdigest()
    for begin in range(1000, len(whole), 7000):
        part.append(whole[begin : begin + 7000])
    assert part.checksum == hashlib.sha256(whole).hexdigest() and part.size == len(whole)


def test_what_does_not_belong_to_the_file_is_cut_off(tmp_path: Path) -> None:
    folder = WaitingFolder(tmp_path)
    (tmp_path / (SUM + PART)).write_bytes(b"0123456789")
    with folder.open(SUM) as part:
        part.read_again(4, lambda: None)
        part.append(b"x")
    assert (tmp_path / (SUM + PART)).read_bytes() == b"0123x"
    with folder.open(SUM) as part:
        part.read_again(100, lambda: None)
        part.begin_again()
        assert (part.size, part.checksum) == (0, hashlib.sha256().hexdigest())
        part.append(b"new")
    assert (tmp_path / (SUM + PART)).read_bytes() == b"new"


def test_reading_again_what_is_here_can_be_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "CHUNK", 10)
    asked: list[int] = []

    def stop_at_the_third() -> None:
        asked.append(1)
        if len(asked) == 3:
            raise Stopped

    with pytest.raises(Stopped):
        Part(io.BytesIO(bytes(1000))).read_again(1000, stop_at_the_third)
    assert len(asked) == 3


def test_what_was_written_goes_to_the_disk_again_and_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "WRITTEN_AT_ONCE", 100)
    synced: list[int] = []
    monkeypatch.setattr(os, "fsync", lambda number: synced.append(os.fstat(number).st_size))
    with WaitingFolder(tmp_path).open(SUM) as part:
        written = [part.append(bytes(40)) for _ in range(6)]
    assert written == [False, False, True, False, False, True] and synced == [120, 240]


# ---------------------------------------------------------------------------------------------- the folder
def test_room_is_what_is_free_and_what_is_left_of_others_but_never_the_last_gigabyte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Disk:
        free = KEPT_FREE + 1000

    monkeypatch.setattr(module.shutil, "disk_usage", lambda _path: Disk)
    folder = WaitingFolder(tmp_path)
    assert folder.room(SUM) == 1000
    (tmp_path / (SUM + PART)).write_bytes(bytes(7))
    (tmp_path / (OTHER + PART)).write_bytes(bytes(30))
    (tmp_path / "old.gguf").write_bytes(bytes(400))
    (tmp_path / "a folder").mkdir()
    assert folder.room(SUM) == 1430 and folder.room() == 1437
    Disk.free = 5
    assert folder.room() < 0


def test_the_part_of_one_file_is_kept_and_everything_else_goes(tmp_path: Path) -> None:
    folder = WaitingFolder(tmp_path)
    for name in (SUM + PART, OTHER + PART, "old.gguf", ".strange"):
        (tmp_path / name).write_bytes(b"x")
    folder.clear(but=SUM)
    assert [path.name for path in tmp_path.iterdir()] == [SUM + PART]
    assert (folder.size_of(SUM), folder.size_of(OTHER)) == (1, 0)
    folder.drop(SUM)
    folder.drop(SUM)
    folder.clear()
    assert list(tmp_path.iterdir()) == []


def test_a_complete_file_gets_its_name_and_only_then_can_the_store_read_it(tmp_path: Path) -> None:
    folder = WaitingFolder(tmp_path)
    with folder.open(SUM) as part:
        part.append(b"model")
    if os.name == "posix":
        assert stat.S_IMODE((tmp_path / (SUM + PART)).stat().st_mode) == 0o600
    folder.accept(SUM, "toy.gguf")
    assert (tmp_path / "toy.gguf").read_bytes() == b"model" and folder.holds("toy.gguf")
    assert not folder.holds(None) and not folder.holds("other.gguf") and folder.size_of(SUM) == 0
    if os.name == "posix":
        assert stat.S_IMODE((tmp_path / "toy.gguf").stat().st_mode) == 0o640


@on_linux
def test_nothing_is_written_through_what_is_not_a_plain_file(tmp_path: Path) -> None:
    """The store may write in this folder as well, and it reads what strangers have made."""
    folder, mine = WaitingFolder(tmp_path), tmp_path / "mine"
    mine.mkdir()
    (mine / "secret").write_bytes(b"secret")
    part = tmp_path / (SUM + PART)
    part.symlink_to(mine / "secret")
    with pytest.raises(OSError):
        folder.open(SUM)
    folder.clear()
    os.mkfifo(part)
    with pytest.raises(OSError, match="plain file"):
        folder.open(SUM)
    folder.clear()
    assert (mine / "secret").read_bytes() == b"secret" and not part.exists()


# ---------------------------------------------------------------------------------------------- the note
HALF = State(DOWNLOADING, "a/b", "x.gguf", 10, 5, sha256=SUM)


def test_what_was_written_down_is_read_again(tmp_path: Path) -> None:
    assert read_state(tmp_path) == State()
    for state in (HALF, replace(HALF, phase=FAILED, reason="gated", message="No \N{SNOWMAN}."), State()):
        write_state(tmp_path, state, lasting=state is HALF)
        assert read_state(tmp_path) == state
    assert [path.name for path in tmp_path.iterdir()] == [STATE], "nothing half written stays"
    if os.name == "posix":
        assert stat.S_IMODE((tmp_path / STATE).stat().st_mode) == 0o640


GOOD = asdict(HALF)


@pytest.mark.parametrize(
    "raw",
    [
        b"", b"{", b"[]", b"7", b"null", b"\xff", b"[" * 100_000, b"\0" * 300,
        *(json.dumps({**GOOD, **changed}).encode() for changed in (
            {"phase": "flying"}, {"phase": None}, {"phase": ["idle"]}, {"file": 7}, {"message": None}, {"reason": 7},
            {"path": 7}, {"sha256": None}, {"size_bytes": "10"}, {"size_bytes": -1}, {"received_bytes": True},
            {"received_bytes": 1.5},
        )),
        *(json.dumps({key: value for key, value in GOOD.items() if key != left_out}).encode() for left_out in GOOD),
        json.dumps(GOOD).encode() + b" " * 70_000 + b"x",
    ],
    ids=lambda raw: ascii(raw[-60:]),
)  # fmt: skip
def test_a_note_that_cannot_be_understood_says_nothing(tmp_path: Path, raw: bytes) -> None:
    (tmp_path / STATE).write_bytes(raw)
    understood = read_state(tmp_path)
    assert understood == State() or raw.startswith(json.dumps(GOOD).encode())


def test_a_newer_version_may_say_more(tmp_path: Path) -> None:
    (tmp_path / STATE).write_bytes(json.dumps({**GOOD, "speed": 7}).encode())
    assert read_state(tmp_path) == HALF


@on_linux
def test_whoever_reads_the_note_always_finds_all_of_it(tmp_path: Path) -> None:
    write_state(tmp_path, HALF, lasting=False)
    over, seen, problems = threading.Event(), set(), []

    def read() -> None:
        while not over.is_set():
            try:
                seen.add(json.loads((tmp_path / STATE).read_bytes())["received_bytes"])
            except (OSError, ValueError) as error:
                problems.append(error)

    readers = [threading.Thread(target=read) for _ in range(3)]
    for reader in readers:
        reader.start()
    for count in range(2000):
        write_state(tmp_path, replace(HALF, received_bytes=count), lasting=False)
    over.set()
    for reader in readers:
        reader.join()
    assert problems == [] and len(seen) > 5


@on_linux
def test_from_outside_a_download_that_nobody_is_working_on_is_an_interrupted_one(tmp_path: Path) -> None:
    write_state(tmp_path, HALF, lasting=False)
    dead = seen_from_outside(tmp_path)
    assert (dead.phase, dead.reason, dead.message) == (FAILED, NO_CONNECTION, INTERRUPTED)
    assert (dead.file, dead.received_bytes) == (HALF.file, HALF.received_bytes)
    at_work = Running(tmp_path)
    assert stat.S_IMODE((tmp_path / RUNNING).stat().st_mode) == 0o640
    assert seen_from_outside(tmp_path) == HALF
    at_work.close()
    assert seen_from_outside(tmp_path) == dead
    for phase in PHASES - {DOWNLOADING}:
        write_state(tmp_path, replace(HALF, phase=phase), lasting=False)
        assert seen_from_outside(tmp_path).phase == phase


def at_once(look: Callable[[], State]) -> State:
    """What it sees. One that waits for somebody fails the test, instead of standing still together with it."""
    seen: list[State] = []
    looking = threading.Thread(target=lambda: seen.append(look()), daemon=True)
    looking.start()
    looking.join(10)
    assert seen, "it waits"
    return seen[0]


@on_linux
@pytest.mark.parametrize("name", [STATE, RUNNING])
@pytest.mark.parametrize("kind", ["a pipe", "a link", "a link to a pipe", "a link to nowhere", "a folder"])
def test_whatever_lies_there_instead_looking_at_it_takes_no_time_and_leads_nowhere(
    tmp_path: Path, name: str, kind: str
) -> None:
    """The backend looks, and the folder belongs to an account that talks to strangers."""
    elsewhere, note = tmp_path / "elsewhere", tmp_path / "note"
    elsewhere.mkdir()
    note.mkdir()
    write_state(elsewhere, HALF, lasting=False)
    write_state(note, HALF, lasting=False)
    at_work = Running(elsewhere)  # what a link would lead to looks good, and as if somebody were at work
    (note / name).unlink(missing_ok=True)
    os.mkfifo(elsewhere / "pipe")
    {
        "a pipe": lambda: os.mkfifo(note / name),
        "a link": lambda: (note / name).symlink_to(elsewhere / name),
        "a link to a pipe": lambda: (note / name).symlink_to(elsewhere / "pipe"),
        "a link to nowhere": lambda: (note / name).symlink_to(elsewhere / "nothing"),
        "a folder": lambda: (note / name).mkdir(),
    }[kind]()
    expected = State() if name == STATE else interrupted(HALF)
    assert at_once(lambda: seen_from_outside(note)) == expected
    at_work.close()


@on_linux
def test_a_process_that_is_killed_does_not_count_as_running(tmp_path: Path) -> None:
    write_state(tmp_path, HALF, lasting=False)
    program = "import sys, time, pathlib; from model_runtime.downloads.state import Running; "
    program += "held = Running(pathlib.Path(sys.argv[1])); print('ready', flush=True); time.sleep(60)"
    service = subprocess.Popen([sys.executable, "-c", program, str(tmp_path)], stdout=subprocess.PIPE)  # noqa: S603
    assert service.stdout is not None and service.stdout.readline() == b"ready\n"
    assert seen_from_outside(tmp_path) == HALF
    service.kill()
    service.wait()
    service.stdout.close()
    assert seen_from_outside(tmp_path).phase == FAILED


# ---------------------------------------------------------------------------------------------- the rules
@pytest.mark.parametrize(
    ("file", "reason"),
    [
        ("toy.gguf", None),
        ("a/toy-Q4_K_M.gguf", None),
        ("toy-00001-of-00001.gguf", None),
        ("toy-00001-of-00002.gguf", "one-part"),
        ("a/toy-00012-of-00013.GGUF", "one-part"),
        ("toy-1-of-2.gguf", None),
        ("mmproj-F16.gguf", "other-kind"),
        ("a/toy.MMPROJ-f16.gguf", "other-kind"),
        ("mmproj/toy.gguf", None),
        ("mtp-toy-Q4_0.gguf", "other-kind"),
        ("MTP/mtp-toy.gguf", "other-kind"),
        ("a/DFlash-toy.gguf", "other-kind"),
        ("dspark-toy.gguf", "other-kind"),
        ("eagle3-toy.gguf", "other-kind"),
        ("mtp.gguf", "other-kind"),
        ("mtp/toy.gguf", None),
        ("toy-mtp-Q4_0.gguf", None),  # it can be a whole model that has such layers of its own
        ("mtpoetry.gguf", None),
    ],
)
def test_what_the_name_of_a_file_says(file: str, reason: str | None) -> None:
    found = objection(file, 5, 1000)
    assert (found and found[0]) == reason
    if found:
        assert found[1].endswith(".")


@pytest.mark.parametrize(
    ("size", "room", "here", "fits"),
    [(100, 200, 0, True), (100, 199, 0, False), (100, 199, 1, True), (100, 100, 100, True), (100, -5, 100, False)],
)
def test_there_has_to_be_room_for_two_of_it(size: int, room: int, here: int, fits: bool) -> None:
    found = objection("toy.gguf", size, room, here)
    assert (found is None) == fits
    assert fits or found[0] == "no-room"


def test_a_file_that_is_too_large_is_refused_in_words_with_numbers() -> None:
    reason, message = objection("toy.gguf", 5 * GIB, 8 * GIB) or ("", "")
    assert reason == "no-room" and "takes 10.0 GiB, and there are 8.0 GiB" in message
    assert "0.0 GiB for it" in (objection("toy.gguf", GIB, -GIB) or ("", ""))[1]


def test_the_note_says_everything_the_page_and_the_store_need() -> None:
    names: Any = set(asdict(State()))
    contract = {
        "phase", "repository", "file", "size_bytes", "received_bytes", "reason", "message", "path"
    }  # fmt: skip
    assert names == contract | {"sha256"} and State().path is None and State(RECEIVED).reason is None

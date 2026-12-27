"""Bringing in a model: complete and checked, or not at all, whatever happens in the middle of it."""

from __future__ import annotations

import errno
import hashlib
import logging
import os
import stat
import threading
from pathlib import Path
from typing import Any

import pytest

from helper_service import errors
from helper_service.errors import HelperError
from model_runtime.manager.checksum_list import LIST
from model_runtime.store import importer as module
from model_runtime.store.disc import Disc, DiscError
from model_runtime.store.folder import INCOMING
from model_runtime.store.importer import COPYING, Importer
from model_runtime.store.waiting import Waiting
from model_runtime.tests.store_support import HANG_TIMEOUT, TOY, Computer, wait_for

LOG = logging.getLogger("models")
TOY_SUM = hashlib.sha256(TOY).hexdigest()


@pytest.fixture(autouse=True)
def small_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    """The toy model is small. So that there is a middle to look at, it is copied in small pieces."""
    monkeypatch.setattr(module, "CHUNK", 64 * 1024)
    monkeypatch.setattr(module, "WRITTEN_AT_ONCE", 256 * 1024)


@pytest.fixture
def computer(tmp_path: Path) -> Computer:
    return Computer(tmp_path)


@pytest.fixture
def importer(computer: Computer) -> Importer:
    return Importer(computer.drives, computer.folder, computer.waiting, LOG)


def finished(importer: Importer) -> dict[str, Any]:
    wait_for(lambda: importer.state()["phase"] != COPYING, "the end of the import")
    return importer.state()


def refusal(importer: Importer, drive: str = "sr0", path: str = "toy.gguf", size: int = len(TOY)) -> HelperError:
    with pytest.raises(HelperError) as caught:
        importer.start(drive, path, size)
    assert importer.state()["phase"] != COPYING
    return caught.value


def test_a_good_model_arrives_as_it_was_and_its_checksum_was_compared(computer: Computer, importer: Importer) -> None:
    computer.insert({"toy.gguf": TOY})
    assert importer.state()["phase"] == "idle"
    importer.start("sr0", "toy.gguf", len(TOY))
    assert finished(importer) == {
        "phase": "done",
        "name": "Toy model",
        "file": "toy.gguf",
        "size_bytes": len(TOY),
        "copied_bytes": len(TOY),
        "compared": True,
        "reason": None,
        "message": "",
    }
    assert computer.stored() == ["toy.gguf"] and (computer.models / "toy.gguf").read_bytes() == TOY
    assert (computer.models / LIST).read_text() == f"{TOY_SUM}  toy.gguf\n"


def test_without_a_checksum_on_the_disc_it_says_that_nothing_was_compared(
    computer: Computer, importer: Importer
) -> None:
    computer.insert({"toy.gguf": TOY}, checksums=False)
    importer.start("sr0", "toy.gguf", len(TOY))
    end = finished(importer)
    assert (end["phase"], end["compared"]) == ("done", False)
    assert (computer.models / LIST).read_text() == f"{TOY_SUM}  toy.gguf\n"


def test_nobody_sees_a_model_before_it_is_complete(computer: Computer, importer: Importer) -> None:
    computer.insert({"toy.gguf": TOY})
    computer.folder.gate.clear()
    importer.start("sr0", "toy.gguf", len(TOY))
    wait_for(lambda: computer.stored() == [INCOMING], "the first piece")
    state = importer.state()
    assert (state["phase"], state["name"], state["file"]) == (COPYING, "Toy model", "toy.gguf")
    assert state["copied_bytes"] < len(TOY)
    with pytest.raises(HelperError) as caught:
        importer.start("sr0", "toy.gguf", len(TOY))
    assert caught.value.code == errors.WRONG_PHASE, "one at a time"
    computer.folder.gate.set()
    assert finished(importer)["phase"] == "done"
    assert computer.stored() == ["toy.gguf"]


def test_a_single_wrong_bit_in_the_weights_is_noticed_and_nothing_stays(
    computer: Computer, importer: Importer, caplog: pytest.LogCaptureFixture
) -> None:
    computer.insert({"toy.gguf": TOY})
    computer.damage("toy.gguf")
    importer.start("sr0", "toy.gguf", len(TOY))
    with caplog.at_level(logging.INFO):
        failed = finished(importer)
    assert (failed["phase"], failed["reason"]) == ("failed", "checksum")
    assert "damaged" in failed["message"]
    assert computer.stored() == []


def test_what_cannot_be_brought_in_is_refused_before_anything_is_copied(
    computer: Computer, importer: Importer, monkeypatch: pytest.MonkeyPatch
) -> None:
    computer.insert({"toy.gguf": TOY, "letter.gguf": b"Dear Sir", "cut.gguf": TOY[:-100]})
    assert refusal(importer, path="letter.gguf", size=8).reason == "not-a-model"
    assert refusal(importer, path="cut.gguf", size=len(TOY) - 100).reason == "cut-off"
    monkeypatch.setattr(computer.folder, "room", lambda: len(TOY) - 1)
    assert refusal(importer).reason == "no-room"
    monkeypatch.undo()
    (computer.models / "toy.gguf").write_bytes(b"the first one")
    assert refusal(importer).reason == "already-there"
    assert computer.stored() == ["toy.gguf"] and (computer.models / "toy.gguf").read_bytes() == b"the first one"


def test_only_what_was_shown_is_brought_in(computer: Computer, importer: Importer) -> None:
    computer.insert({"toy.gguf": TOY})
    for path, size in (("toy.gguf", len(TOY) - 1), ("../models/toy.gguf", len(TOY)), ("", 0)):
        assert refusal(importer, path=path, size=size).reason == "changed"
    assert refusal(importer, drive="sr7").reason == "unreadable"
    (computer.dev / "sr0").write_bytes(b"another disc")
    assert refusal(importer).reason == "other-format"
    assert computer.stored() == []


def test_the_disc_is_closed_again_however_it_ends(
    computer: Computer, importer: Importer, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed: list[Disc] = []
    monkeypatch.setattr(Disc, "close", lambda disc: closed.append(disc) or disc._source.close())
    computer.insert({"toy.gguf": TOY, "letter.gguf": b"Dear Sir"})
    refusal(importer, path="letter.gguf", size=8)
    refusal(importer, path="missing.gguf")
    assert len(closed) == 2
    importer.start("sr0", "toy.gguf", len(TOY))
    finished(importer)
    assert len(closed) == 3


def test_a_list_of_checksums_that_is_gone_at_the_last_moment_ends_the_import_and_not_the_store(
    computer: Computer, importer: Importer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The state must never say that something is being copied when nothing is: no other model could come in then."""

    def unreadable(*_arguments: object) -> set[str]:
        raise DiscError("unreadable", "The disc can no longer be read. Is it still in the drive?")

    computer.insert({"toy.gguf": TOY})
    monkeypatch.setattr(module, "checksums", unreadable)
    importer.start("sr0", "toy.gguf", len(TOY))
    assert finished(importer)["reason"] == "unreadable"
    monkeypatch.undo()
    importer.start("sr0", "toy.gguf", len(TOY))
    assert finished(importer)["phase"] == "done"


def test_a_thread_that_cannot_start_leaves_the_store_as_it_was(
    computer: Computer, importer: Importer, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(_thread: threading.Thread) -> None:
        raise RuntimeError("can't start new thread")

    computer.insert({"toy.gguf": TOY})
    with monkeypatch.context() as for_a_while:
        for_a_while.setattr(threading.Thread, "start", refused)
        with pytest.raises(RuntimeError):
            importer.start("sr0", "toy.gguf", len(TOY))
    assert importer.state()["phase"] == "idle"
    importer.cancel()  # there is nothing to stop, and that is fine
    importer.start("sr0", "toy.gguf", len(TOY))
    assert finished(importer)["phase"] == "done"


def test_a_disc_that_is_pulled_out_in_the_middle_leaves_nothing_behind(
    computer: Computer, importer: Importer, monkeypatch: pytest.MonkeyPatch
) -> None:
    computer.insert({"toy.gguf": TOY})
    computer.folder.gate.clear()
    importer.start("sr0", "toy.gguf", len(TOY))
    wait_for(lambda: computer.stored() == [INCOMING], "the first piece")

    def gone(_disc: Disc, _position: int, _size: int) -> bytes:
        raise DiscError("unreadable", "The disc can no longer be read. Is it still in the drive?")

    monkeypatch.setattr(Disc, "read", gone)
    computer.folder.gate.set()
    failed = finished(importer)
    assert (failed["phase"], failed["reason"]) == ("failed", "unreadable")
    assert computer.stored() == []


@pytest.mark.parametrize(
    ("number", "reason"), [(errno.ENOSPC, "no-room"), (errno.EDQUOT, "no-room"), (errno.EIO, "not-written")]
)
def test_a_disk_that_fails_leaves_nothing_behind(
    computer: Computer, importer: Importer, number: int, reason: str
) -> None:
    computer.insert({"toy.gguf": TOY})
    computer.folder.error = OSError(number, "x")
    importer.start("sr0", "toy.gguf", len(TOY))
    assert finished(importer)["reason"] == reason
    assert computer.stored() == []
    computer.folder.error = None
    importer.start("sr0", "toy.gguf", len(TOY))
    assert finished(importer)["phase"] == "done", "and the next one works again"


def test_a_disk_that_takes_nothing_any_more_not_even_a_deletion_ends_the_import_too(
    computer: Computer, importer: Importer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kernel does this to a disk with errors: it can only be read from then on."""

    def refused() -> None:
        raise OSError(errno.EROFS, "Read-only file system")

    computer.insert({"toy.gguf": TOY})
    computer.folder.gate.clear()
    importer.start("sr0", "toy.gguf", len(TOY))
    wait_for(lambda: computer.stored() == [INCOMING], "the first piece")
    monkeypatch.setattr(computer.folder, "discard", refused)
    computer.folder.error = OSError(errno.EIO, "x")
    computer.folder.gate.set()
    assert finished(importer)["reason"] == "not-written"


def test_a_mistake_of_ours_ends_the_import_too(
    computer: Computer, importer: Importer, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(_name: str, _checksum: str) -> None:
        raise RuntimeError("a mistake")

    monkeypatch.setattr(computer.folder, "accept", broken)
    computer.insert({"toy.gguf": TOY})
    importer.start("sr0", "toy.gguf", len(TOY))
    failed = finished(importer)
    assert (failed["phase"], failed["reason"]) == ("failed", "internal")
    assert "a mistake" in caplog.text and "a mistake" not in failed["message"]
    assert computer.stored() == []


def test_it_can_be_stopped_and_started_again(computer: Computer, importer: Importer) -> None:
    importer.cancel()
    assert importer.state()["phase"] == "idle", "there was nothing to stop"
    computer.insert({"toy.gguf": TOY})
    computer.folder.gate.clear()
    importer.start("sr0", "toy.gguf", len(TOY))
    wait_for(lambda: computer.stored() == [INCOMING], "the first piece")
    stopping = threading.Thread(target=importer.cancel)
    stopping.start()
    wait_for(importer._stop.is_set, "the wish to stop")
    stopping.join(0.2)
    assert stopping.is_alive(), "it is only over when the copying has ended"
    computer.folder.gate.set()
    stopping.join(HANG_TIMEOUT)
    assert importer.state()["phase"] == "stopped" and computer.stored() == []

    importer.start("sr0", "toy.gguf", len(TOY))
    assert finished(importer)["phase"] == "done"
    importer.cancel()
    assert importer.state()["phase"] == "done" and computer.stored() == ["toy.gguf"], "too late to stop it"


# ---------------------------------------------------------------------------------------------- finished downloads
@pytest.mark.parametrize("checksum", [TOY_SUM, None])
def test_a_download_comes_in_like_a_file_from_a_disc_and_waits_no_longer(
    computer: Computer, importer: Importer, checksum: str | None
) -> None:
    (computer.waiting / "toy.gguf").write_bytes(TOY)
    importer.take("toy.gguf", checksum)
    end = finished(importer)
    assert (end["phase"], end["file"], end["compared"]) == ("done", "toy.gguf", checksum is not None)
    assert (computer.models / "toy.gguf").read_bytes() == TOY and computer.stored() == ["toy.gguf"]
    assert list(computer.waiting.iterdir()) == []


def test_a_download_that_is_not_what_it_should_be_is_refused_and_removed(
    computer: Computer, importer: Importer
) -> None:
    waiting = computer.waiting / "toy.gguf"
    waiting.write_bytes(TOY)
    importer.take("toy.gguf", "ab" * 32)
    assert finished(importer)["reason"] == "checksum"
    assert computer.stored() == [] and not waiting.exists()
    waiting.write_bytes(b"Dear Sir")
    with pytest.raises(HelperError) as caught:
        importer.take("toy.gguf", None)
    assert caught.value.reason == "not-a-model" and not waiting.exists()
    with pytest.raises(HelperError) as caught:
        importer.take("toy.gguf", None)
    assert caught.value.reason == "changed", "there is nothing any more"
    with pytest.raises(ValueError, match="name of a model"):
        importer.take("../toy.gguf", None)


def test_a_download_waits_while_another_model_comes_in(computer: Computer, importer: Importer) -> None:
    (computer.waiting / "other.gguf").write_bytes(TOY)
    computer.insert({"toy.gguf": TOY})
    computer.folder.gate.clear()
    importer.start("sr0", "toy.gguf", len(TOY))
    with pytest.raises(HelperError) as caught:
        importer.take("other.gguf", None)
    assert caught.value.code == errors.WRONG_PHASE and (computer.waiting / "other.gguf").exists()
    computer.folder.gate.set()
    finished(importer)


@pytest.mark.skipif(os.name != "posix", reason="links and pipes as Linux has them")
def test_only_a_plain_file_is_taken_from_the_folder_of_the_downloads(computer: Computer, importer: Importer) -> None:
    """The account that downloads could have been taken over: it must not get the store to read something for it."""
    (computer.base / "secret.gguf").write_bytes(TOY)
    (computer.waiting / "link.gguf").symlink_to(computer.base / "secret.gguf")
    os.mkfifo(computer.waiting / "pipe.gguf")
    for name in ("link.gguf", "pipe.gguf"):
        with pytest.raises(HelperError) as caught:
            importer.take(name, None)
        assert caught.value.reason == "unreadable"
    assert (computer.base / "secret.gguf").exists() and computer.stored() == []


@pytest.mark.skipif(os.name != "posix", reason="pipes as Linux has them")
def test_a_download_that_is_swapped_after_the_first_look_does_not_hold_up_the_store(computer: Computer) -> None:
    file = computer.waiting / "toy.gguf"
    file.write_bytes(TOY)
    waiting = Waiting(computer.waiting, "toy.gguf")
    file.unlink()
    os.mkfifo(file)
    ends = []

    def read() -> None:
        with pytest.raises(DiscError, match="cannot be read") as caught:
            waiting.open(waiting.files[0])
        ends.append(caught.value.reason)

    reading = threading.Thread(target=read, daemon=True)  # a mistake would wait for ever: not the test as well
    reading.start()
    reading.join(HANG_TIMEOUT)
    assert ends == ["unreadable"]


def test_what_is_left_from_before_the_power_failed_is_removed_at_the_start(computer: Computer) -> None:
    (computer.models / INCOMING).write_bytes(TOY[:1000])
    Importer(computer.drives, computer.folder, computer.waiting, LOG)
    assert computer.stored() == []


def test_the_store_starts_although_the_disk_takes_nothing_any_more(
    computer: Computer, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def refused() -> None:
        raise OSError(errno.EROFS, "Read-only file system")

    monkeypatch.setattr(computer.folder, "discard", refused)
    assert Importer(computer.drives, computer.folder, computer.waiting, LOG).state()["phase"] == "idle"
    assert "Read-only file system" in caplog.text


def test_what_was_written_goes_to_the_disk_in_between(
    computer: Computer, importer: Importer, monkeypatch: pytest.MonkeyPatch
) -> None:
    written = []
    sync = module.os.fsync

    def noted(number: int) -> None:
        facts = module.os.fstat(number)
        if stat.S_ISREG(facts.st_mode):  # and not the folder, whose turn comes with the name
            written.append(facts.st_size)
        sync(number)

    monkeypatch.setattr(module.os, "fsync", noted)
    computer.insert({"toy.gguf": TOY})
    importer.start("sr0", "toy.gguf", len(TOY))
    finished(importer)
    assert len(written) >= len(TOY) // (256 * 1024) + 1
    assert len(TOY) in written, "all of it, before the file gets its name"


def test_two_checksums_that_disagree_are_as_good_as_a_wrong_one(computer: Computer, importer: Importer) -> None:
    """The maker of the disc has written the right one into its list, and somebody else another one beside the file."""
    computer.insert({"toy.gguf": TOY, "toy.gguf.sha256": b"ab" * 32})
    importer.start("sr0", "toy.gguf", len(TOY))
    assert finished(importer)["reason"] == "checksum"

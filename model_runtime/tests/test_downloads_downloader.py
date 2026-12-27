"""Fetching a file: complete and with the right checksum, or not at all, whatever happens in the middle of it."""

from __future__ import annotations

import errno
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from helper_service import errors
from helper_service.errors import HelperError
from model_runtime.downloads import downloader as module
from model_runtime.downloads import folder as folder_module
from model_runtime.downloads.downloader import PAUSES, Downloader
from model_runtime.downloads.folder import PART, Part
from model_runtime.downloads.internet import HubError
from model_runtime.downloads.state import (
    DOWNLOADING,
    FAILED,
    IDLE,
    INTERRUPTED,
    RECEIVED,
    STATE,
    STOPPED,
    State,
    read_state,
    write_state,
)
from model_runtime.store.folder import KEPT_FREE
from model_runtime.tests.downloads_support import REPOSITORY, TOY, Computer, finished
from model_runtime.tests.made_up_hub import ADDRESS, CONTENT, Request
from model_runtime.tests.store_support import wait_for

SIZE = len(TOY)


@pytest.fixture(autouse=True)
def in_a_hurry(monkeypatch: pytest.MonkeyPatch) -> None:
    """The file is small and nobody wants to wait: small pieces, short pauses, and a note after every piece."""
    monkeypatch.setattr(module, "PAUSES", tuple(0.01 for _ in PAUSES))
    monkeypatch.setattr(module, "CHUNK", 32 * 1024)
    monkeypatch.setattr(module, "ENOUGH", 64 * 1024)
    monkeypatch.setattr(module, "TOLD", 0.0)
    monkeypatch.setattr(folder_module, "WRITTEN_AT_ONCE", 128 * 1024)


@pytest.fixture
def computer(tmp_path: Path) -> Iterator[Computer]:
    computer = Computer(tmp_path)
    yield computer
    computer.hub.close()


@pytest.fixture
def downloader(computer: Computer) -> Downloader:
    return computer.downloader()


def refusal(downloader: Downloader, wanted: Any) -> HelperError:
    with pytest.raises(HelperError) as caught:
        downloader.start(wanted)
    return caught.value


def ranges(computer: Computer) -> list[str | None]:
    """With which byte each request for the content began."""
    return [request.headers["Range"] for request in computer.hub.asked_for(CONTENT)]


def note_when(computer: Computer, downloader: Downloader, holds: Callable[[State], bool], what: str) -> State:
    """The note once this is true. It is read only once: Windows does not replace a file that somebody is reading."""
    wait_for(lambda: holds(downloader.state()), what)
    time.sleep(0.1)
    return read_state(computer.notes)


def is_failed(computer: Computer, state: State, reason: str) -> bool:
    """It has failed for this reason, says so in the note as well, and nothing of the file was kept."""
    assert (state.phase, state.reason) == (FAILED, reason), state
    assert state.message.endswith(".") and read_state(computer.notes) == state
    assert computer.here() == {} and state.received_bytes == 0 and state.path is None
    return True


# ---------------------------------------------------------------------------------------------- when all goes well
def test_a_file_comes_in_complete_and_the_note_says_so(computer: Computer, downloader: Downloader) -> None:
    wanted = computer.publish(file="Q4/Toy Model.gguf")
    downloader.start(wanted)
    assert downloader.state().phase in {DOWNLOADING, RECEIVED}
    end = finished(downloader)
    assert end.path is not None and end.path.startswith("Toy-Model-")
    assert end == State(RECEIVED, REPOSITORY, "Q4/Toy Model.gguf", SIZE, SIZE, None, "", end.path, wanted.sha256)
    assert read_state(computer.notes) == end
    assert computer.here() == {end.path: SIZE} and (computer.waiting / end.path).read_bytes() == TOY
    assert ranges(computer) == [None]


def test_how_far_it_is_can_be_followed_and_nobody_sees_a_model_before_it_is_complete(
    computer: Computer, downloader: Downloader
) -> None:
    go_on = threading.Event()
    wanted = computer.publish()
    computer.hub.next[CONTENT] = [computer.hub.wait_after(SIZE // 2, go_on)]
    downloader.start(wanted)
    note = note_when(computer, downloader, lambda state: state.received_bytes == SIZE // 2, "the half")
    assert (note.phase, note.size_bytes, note.path) == (DOWNLOADING, SIZE, None) and downloader.busy()
    assert list(computer.here()) == [wanted.sha256 + PART]
    again = refusal(downloader, wanted)
    assert again.code == errors.WRONG_PHASE, "one at a time"
    go_on.set()
    assert finished(downloader).phase == RECEIVED and list(computer.here()) == ["toy.gguf"]


def test_an_empty_answer_at_the_end_is_not_waited_for(computer: Computer, downloader: Downloader) -> None:
    began = time.monotonic()
    downloader.start(computer.publish())
    assert finished(downloader).phase == RECEIVED
    assert time.monotonic() - began < 10


# --------------------------------------------------------------------------------------------- a connection that breaks
def test_a_connection_that_breaks_goes_on_where_it_stopped(computer: Computer, downloader: Downloader) -> None:
    hub, wanted = computer.hub, computer.publish()
    hub.next[CONTENT] = [hub.break_after(300_000), hub.break_after(100_000), hub.break_after(0)]
    downloader.start(wanted)
    end = finished(downloader)
    assert end.phase == RECEIVED and (computer.waiting / "toy.gguf").read_bytes() == TOY
    assert ranges(computer) == [None, "bytes=300000-", "bytes=400000-", "bytes=400000-"]
    assert len(hub.asked_for(ADDRESS)) == 4, "the address of a file is only good for a while, so it is asked for again"


def test_it_goes_on_for_as_long_as_something_comes_of_it(
    computer: Computer, downloader: Downloader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "PAUSES", (0.0,))
    computer.hub.always[CONTENT] = computer.hub.break_after(64 * 1024)
    downloader.start(computer.publish())
    assert finished(downloader).phase == RECEIVED
    assert len(ranges(computer)) == 1 + (SIZE - 1) // (64 * 1024)


@pytest.mark.parametrize("little", [0, 1000])
def test_it_gives_up_when_nothing_comes_of_it_and_keeps_what_is_here(
    computer: Computer, downloader: Downloader, little: int
) -> None:
    hub, wanted = computer.hub, computer.publish()
    hub.next[CONTENT] = [hub.break_after(300_000)]
    hub.always[CONTENT] = hub.break_after(little)
    downloader.start(wanted)
    end = finished(downloader)
    assert (end.phase, end.reason) == (FAILED, "no-connection") and "goes on from there" in end.message
    here = 300_000 + little * len(PAUSES)
    assert end.received_bytes == here and computer.here() == {wanted.sha256 + PART: here}
    assert len(ranges(computer)) == 1 + len(PAUSES)

    del hub.always[CONTENT]
    downloader.start(wanted)
    assert finished(downloader).phase == RECEIVED and (computer.waiting / "toy.gguf").read_bytes() == TOY
    assert ranges(computer)[-1] == f"bytes={here}-", "it goes on from there"


def test_a_connection_that_stalls_counts_as_broken(
    computer: Computer, downloader: Downloader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "STALLED", 0.3)
    never = threading.Event()
    computer.hub.next[CONTENT] = [computer.hub.wait_after(200_000, never)]
    downloader.start(computer.publish())
    assert finished(downloader).phase == RECEIVED
    assert ranges(computer) == [None, "bytes=200000-"]
    never.set()


def test_a_connection_through_which_next_to_nothing_comes_counts_as_broken(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]
    pace = module._Pace(lambda: now[0])
    for _ in range(3):  # three minutes, each just fast enough
        for _ in range(60):
            now[0] += 1
            pace.came(1024)
    with pytest.raises(HubError, match="too slow") as caught:
        for _ in range(60):
            now[0] += 1
            pace.came(1000)
    assert caught.value.passing


def test_problems_of_the_hub_that_pass_are_waited_for_and_the_page_is_told(
    computer: Computer, downloader: Downloader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "PAUSES", (1.0, 0.0))
    computer.hub.next[ADDRESS] = [lambda request: request.say(503), lambda request: request.say(429)]
    began = time.monotonic()
    downloader.start(computer.publish())
    assert time.monotonic() - began < 1, "whoever has started it hears of the first attempt, and not of the last"
    assert "answer 503" in downloader.state().message
    note = note_when(computer, downloader, lambda state: "answer 503" in state.message, "the word about it")
    assert note.phase == DOWNLOADING and "It is tried again." in note.message
    end = finished(downloader)
    assert (end.phase, end.message) == (RECEIVED, "")


def test_without_any_connection_the_page_can_say_so(computer: Computer, downloader: Downloader) -> None:
    computer.addresses.clear()
    wanted = computer.publish()
    downloader.start(wanted)
    end = finished(downloader)
    assert (end.phase, end.reason) == (FAILED, "no-connection")
    assert "no connection to huggingface.co" in end.message and computer.hub.asked == []


def test_a_hub_that_always_begins_with_the_first_byte_is_no_problem(computer: Computer, downloader: Downloader) -> None:
    def from_the_beginning(request: Request) -> None:
        request.say(200, TOY)

    computer.hub.next[CONTENT] = [computer.hub.break_after(300_000), from_the_beginning]
    downloader.start(computer.publish())
    end = finished(downloader)
    assert (end.phase, end.received_bytes) == (RECEIVED, SIZE)
    assert (computer.waiting / "toy.gguf").read_bytes() == TOY


def test_nor_does_it_keep_us_busy_without_end(computer: Computer, downloader: Downloader) -> None:
    def half_from_the_beginning(request: Request) -> None:
        request.begin(200, Content_Length=SIZE)
        request.wfile.write(TOY[: SIZE // 2])
        request.hang_up()

    computer.hub.always[CONTENT] = half_from_the_beginning
    downloader.start(computer.publish())
    end = finished(downloader)
    assert (end.phase, end.reason, end.received_bytes) == (FAILED, "no-connection", SIZE // 2)
    assert len(ranges(computer)) <= 2 + len(PAUSES)


# ---------------------------------------------------------------------------------------------- the wrong content
def test_a_single_wrong_bit_is_noticed_and_nothing_stays(
    computer: Computer, downloader: Downloader, caplog: pytest.LogCaptureFixture
) -> None:
    damaged = bytearray(TOY)
    damaged[SIZE - 100] ^= 1
    wanted = computer.publish(bytes(damaged), sha256=computer.publish(TOY, "good.gguf").sha256)
    with caplog.at_level(logging.INFO):
        downloader.start(wanted)
        assert is_failed(computer, finished(downloader), "checksum")
    assert "damaged" in downloader.state().message
    assert [record.getMessage() for record in caplog.records] == ["the download has ended: checksum"]


def test_the_checksum_covers_what_came_in_before_the_break_as_well(computer: Computer, downloader: Downloader) -> None:
    """A part can be damaged when the power fails, and the store may write in the folder."""
    wanted = computer.publish()
    (computer.waiting / (wanted.sha256 + PART)).write_bytes(b"\0" + TOY[1:300_000])
    downloader.start(wanted)
    assert is_failed(computer, finished(downloader), "checksum")
    assert ranges(computer) == ["bytes=300000-"]
    downloader.start(wanted)
    assert finished(downloader).phase == RECEIVED, "the next attempt begins anew"


@pytest.mark.parametrize("difference", [-1, 1, -SIZE + 1, 10**15])
def test_a_file_of_another_size_than_the_one_that_was_shown_is_not_taken(
    computer: Computer, downloader: Downloader, difference: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(folder_module.shutil, "disk_usage", lambda _path: type("Disk", (), {"free": 10**18}))
    downloader.start(computer.publish(size=SIZE + difference))
    assert is_failed(computer, finished(downloader), "checksum")


def without_a_length(content: bytes, *, then_hang_up: bool = True) -> Any:
    def reply(request: Request) -> None:
        request.begin(200)
        request.wfile.write(content)
        if not then_hang_up:
            request.wfile.flush()
            time.sleep(5)

    return reply


def test_more_than_the_file_has_is_not_taken_when_nothing_is_said_about_the_length(
    computer: Computer, downloader: Downloader
) -> None:
    computer.hub.always[CONTENT] = without_a_length(TOY + b"and something else")
    downloader.start(computer.publish())
    assert is_failed(computer, finished(downloader), "checksum")


def test_less_than_the_file_has_is_a_connection_that_broke(computer: Computer, downloader: Downloader) -> None:
    computer.hub.next[CONTENT] = [without_a_length(TOY[:-1])]
    downloader.start(computer.publish())
    assert finished(downloader).phase == RECEIVED
    assert ranges(computer) == [None, f"bytes={SIZE - 1}-"]


def test_a_connection_that_stays_open_behind_the_last_byte_does_not_hold_it_up(
    computer: Computer, downloader: Downloader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "STALLED", 0.3)
    computer.hub.next[CONTENT] = [without_a_length(TOY, then_hang_up=False)]
    downloader.start(computer.publish())
    assert finished(downloader).phase == RECEIVED and len(ranges(computer)) == 1


@pytest.mark.parametrize("url", ["https://example.org/toy.gguf", "http://us.aws.cdn.hf.co/toy.gguf"])
def test_being_sent_to_a_foreign_place_ends_it(computer: Computer, downloader: Downloader, url: str) -> None:
    computer.addresses["example.org"] = computer.addresses["huggingface.co"]
    computer.hub.next[ADDRESS] = [computer.hub.send_to_the_file, lambda request: request.send_on(url)]
    computer.hub.next[CONTENT] = [computer.hub.break_after(300_000)]
    downloader.start(computer.publish())
    assert is_failed(computer, finished(downloader), "refused-by-hub")
    assert len(ranges(computer)) == 1


def test_being_sent_around_without_end_ends_it(computer: Computer, downloader: Downloader) -> None:
    computer.hub.always[ADDRESS] = lambda request: request.send_on(request.path)
    downloader.start(computer.publish())
    assert is_failed(computer, finished(downloader), "refused-by-hub")


def test_a_file_that_is_gone_is_told_at_once(computer: Computer, downloader: Downloader) -> None:
    downloader.start(replace(computer.publish(), file="gone.gguf"))
    assert downloader.state().phase == FAILED, "the answer to the start already says so"
    assert is_failed(computer, finished(downloader), "not-found")


def test_what_needs_an_account_is_refused_as_if_it_had_not_begun(computer: Computer, downloader: Downloader) -> None:
    first, second = computer.publish(), computer.publish(TOY[:-7], "second.gguf")
    computer.hub.always[CONTENT] = computer.hub.break_after(0)
    computer.hub.next[CONTENT] = [computer.hub.break_after(300_000)]
    downloader.start(first)
    before = finished(downloader)
    computer.hub.next[ADDRESS] = [lambda request: request.say(401, X_Error_Code="GatedRepo")]
    no = refusal(downloader, second)
    assert (no.code, no.reason) == (errors.REFUSED, "gated") and "account" in no.message
    assert downloader.state() == before == read_state(computer.notes)
    assert computer.here() == {first.sha256 + PART: 300_000}, "and the other one can still go on"


# ---------------------------------------------------------------------------------------------- the disk
def disk_with(free: list[int], monkeypatch: pytest.MonkeyPatch) -> None:
    """So much is free, each time somebody looks; the last one stays."""

    class Disk:
        @property
        def free(self) -> int:
            return KEPT_FREE + (free.pop(0) if len(free) > 1 else free[0])

    monkeypatch.setattr(folder_module.shutil, "disk_usage", lambda _path: Disk())


def test_without_room_for_two_of_it_nothing_begins(
    computer: Computer, downloader: Downloader, monkeypatch: pytest.MonkeyPatch
) -> None:
    disk_with([2 * SIZE - 1], monkeypatch)
    wanted = computer.publish()
    no = refusal(downloader, wanted)
    assert (no.code, no.reason) == (errors.REFUSED, "no-room") and "not enough room" in no.message
    assert (downloader.state().phase, computer.hub.asked, computer.here()) == (IDLE, [], {})
    (computer.waiting / "left over.part").write_bytes(b"x")
    downloader.start(wanted)
    assert finished(downloader).phase == RECEIVED, "what is left of others makes room"
    assert list(computer.here()) == ["toy.gguf"]


@pytest.mark.parametrize("file", ["toy-00001-of-00002.gguf", "mmproj-toy.gguf"])
def test_what_is_no_model_by_itself_is_not_fetched(computer: Computer, downloader: Downloader, file: str) -> None:
    assert refusal(downloader, computer.publish(file=file)).reason in {"one-part", "other-kind"}
    assert computer.hub.asked == []


def test_when_others_need_the_room_it_ends_before_the_disk_is_full(
    computer: Computer, downloader: Downloader, monkeypatch: pytest.MonkeyPatch
) -> None:
    disk_with([2 * SIZE, 2 * SIZE - 128 * 1024, SIZE], monkeypatch)
    downloader.start(computer.publish())
    assert is_failed(computer, finished(downloader), "no-room")


@pytest.mark.parametrize(
    ("error", "reason"),
    [(OSError(errno.ENOSPC, "full"), "no-room"), (OSError(errno.EIO, "broken"), "internal"), (KeyError(), "internal")],
    ids=["full", "broken", "a mistake of ours"],
)
def test_when_it_cannot_be_written_it_ends_with_a_reason(
    computer: Computer, downloader: Downloader, monkeypatch: pytest.MonkeyPatch, error: Exception, reason: str
) -> None:
    def fail(_part: Part, _piece: bytes) -> bool:
        raise error

    monkeypatch.setattr(Part, "append", fail)
    downloader.start(computer.publish())
    assert is_failed(computer, finished(downloader), reason)


def test_a_note_that_cannot_be_written_is_no_reason_to_give_up(
    computer: Computer, downloader: Downloader, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(*_what: object, **_how: object) -> None:
        raise OSError(errno.EIO, "broken")

    monkeypatch.setattr(module, "write_state", fail)
    downloader.start(computer.publish())
    assert finished(downloader).phase == RECEIVED and "could not be written down" in caplog.text


# ---------------------------------------------------------------------------------------------- stopping it
def test_it_can_be_stopped_in_the_middle_and_nothing_stays(computer: Computer, downloader: Downloader) -> None:
    never = threading.Event()
    computer.hub.next[CONTENT] = [computer.hub.wait_after(SIZE // 2, never)]
    downloader.start(computer.publish())
    wait_for(lambda: downloader.state().received_bytes == SIZE // 2, "the half")
    began = time.monotonic()
    downloader.cancel()
    assert time.monotonic() - began < 5, "somebody waits for the answer"
    end = downloader.state()
    assert (end.phase, end.received_bytes, end.reason, end.message) == (STOPPED, 0, None, "")
    assert not downloader.busy() and computer.here() == {} and read_state(computer.notes) == end
    never.set()
    downloader.start(computer.publish(TOY[:-1], "another.gguf"))
    assert finished(downloader).phase == RECEIVED, "and the next one can begin"


def test_it_can_be_stopped_while_it_waits_for_a_better_connection(
    computer: Computer, downloader: Downloader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "PAUSES", (60.0,))
    computer.addresses.clear()
    downloader.start(computer.publish())
    wait_for(lambda: "tried again" in downloader.state().message, "the pause")
    began = time.monotonic()
    downloader.cancel()
    assert downloader.state().phase == STOPPED and time.monotonic() - began < 5


def test_what_is_left_of_a_broken_or_a_finished_one_can_be_deleted(computer: Computer, downloader: Downloader) -> None:
    downloader.cancel()
    assert downloader.state() == State(), "there was none"
    computer.hub.always[CONTENT] = computer.hub.break_after(0)
    computer.hub.next[CONTENT] = [computer.hub.break_after(300_000)]
    downloader.start(computer.publish())
    assert finished(downloader).reason == "no-connection" and computer.here() != {}
    downloader.cancel()
    assert (downloader.state().phase, downloader.state().message, computer.here()) == (STOPPED, "", {})
    del computer.hub.always[CONTENT]
    downloader.start(computer.publish(TOY[:-1], "another.gguf"))
    assert finished(downloader).phase == RECEIVED
    downloader.cancel()
    assert (downloader.state().phase, downloader.state().path, computer.here()) == (STOPPED, None, {})


def test_a_stop_that_takes_too_long_is_said_so(
    computer: Computer, downloader: Downloader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "STOPPING", 0.05)
    monkeypatch.setattr(module, "FIRST_ANSWER", 0.05)
    slow = threading.Event()
    find = computer.look_up
    monkeypatch.setattr(computer.internet, "_look_up", lambda host: (slow.wait(20), find(host))[1])
    downloader.start(computer.publish())
    with pytest.raises(HelperError) as caught:
        downloader.cancel()
    assert caught.value.code == errors.UNAVAILABLE and downloader.busy()
    slow.set()
    assert finished(downloader).phase == STOPPED
    downloader.cancel()
    assert downloader.state().phase == STOPPED


# ---------------------------------------------------------------------------------------------- one after the other
def test_a_finished_one_has_to_be_taken_or_deleted_before_the_next(computer: Computer, downloader: Downloader) -> None:
    """Gigabytes that somebody has waited for must not be lost because they were one second too fast."""
    downloader.start(computer.publish())
    finished(downloader)
    another = computer.publish(TOY[:-1], "another.gguf")
    assert refusal(downloader, another).code == errors.WRONG_PHASE
    (computer.waiting / "toy.gguf").unlink()  # the store has it now
    downloader.start(another)
    assert finished(downloader).path == "another.gguf"


def test_another_file_takes_the_place_of_what_broke_off(computer: Computer, downloader: Downloader) -> None:
    computer.hub.always[CONTENT] = computer.hub.break_after(0)
    computer.hub.next[CONTENT] = [computer.hub.break_after(300_000)]
    downloader.start(computer.publish())
    finished(downloader)
    del computer.hub.always[CONTENT]
    downloader.start(computer.publish(TOY[:-1], "another.gguf"))
    assert finished(downloader).phase == RECEIVED and list(computer.here()) == ["another.gguf"]


# ---------------------------------------------------------------------------------------------- after an interruption
def test_after_a_crash_or_when_the_power_failed_it_goes_on_from_what_is_here(computer: Computer) -> None:
    wanted = computer.publish()
    (computer.waiting / (wanted.sha256 + PART)).write_bytes(TOY[:300_000])
    note = State(DOWNLOADING, REPOSITORY, "toy.gguf", SIZE, 299_000, sha256=wanted.sha256)
    write_state(computer.notes, note, lasting=False)
    after = computer.downloader()
    assert (after.state().phase, after.state().reason) == (FAILED, "no-connection")
    assert after.state().message == INTERRUPTED and read_state(computer.notes) == after.state()
    after.start(wanted)
    assert finished(after).phase == RECEIVED and (computer.waiting / "toy.gguf").read_bytes() == TOY
    assert ranges(computer) == ["bytes=300000-"]


def test_when_the_power_fails_between_the_last_byte_and_the_note_nothing_is_fetched_twice(computer: Computer) -> None:
    before = computer.downloader()
    before.start(computer.publish(file="Q4/Toy Model.gguf"))
    received = finished(before)
    write_state(computer.notes, replace(received, phase=DOWNLOADING, received_bytes=7, path=None), lasting=False)
    after = computer.downloader()
    assert after.state() == received == read_state(computer.notes)


def test_the_same_file_from_another_place_goes_on_as_well(computer: Computer, downloader: Downloader) -> None:
    """Its checksum says that it is the same. The version may have changed because of a word in the description."""
    wanted = computer.hub.publish("other/Copy", "renamed.gguf", TOY)
    (computer.waiting / (wanted.sha256 + PART)).write_bytes(TOY[:300_000])
    downloader.start(wanted)
    assert finished(downloader).path == "renamed.gguf" and ranges(computer) == ["bytes=300000-"]


@pytest.mark.parametrize("note", [b"", b"{", b"\0" * 200], ids=["empty", "half", "zeros"])
def test_a_note_that_was_lost_with_the_power_costs_nothing(computer: Computer, note: bytes) -> None:
    wanted = computer.publish()
    (computer.waiting / (wanted.sha256 + PART)).write_bytes(TOY[:300_000])
    (computer.notes / STATE).write_bytes(note)
    after = computer.downloader()
    assert after.state() == State()
    after.start(wanted)
    assert finished(after).phase == RECEIVED and ranges(computer) == ["bytes=300000-"]


def test_when_all_was_here_already_only_the_checksum_is_compared(computer: Computer, downloader: Downloader) -> None:
    wanted = computer.publish()
    (computer.waiting / (wanted.sha256 + PART)).write_bytes(TOY + b"more")
    downloader.start(wanted)
    assert finished(downloader).phase == RECEIVED and computer.hub.asked == []
    assert (computer.waiting / "toy.gguf").read_bytes() == TOY


def test_when_the_service_ends_what_has_come_in_is_kept(computer: Computer, downloader: Downloader) -> None:
    never, wanted = threading.Event(), computer.publish()
    computer.hub.next[CONTENT] = [computer.hub.wait_after(SIZE // 2, never)]
    downloader.start(wanted)
    wait_for(lambda: downloader.state().received_bytes == SIZE // 2, "the half")
    downloader.close()
    note = read_state(computer.notes)
    assert (note.phase, note.reason, note.message) == (FAILED, "no-connection", INTERRUPTED)
    assert computer.here() == {wanted.sha256 + PART: SIZE // 2}
    never.set()
    after = computer.downloader()
    after.start(wanted)
    assert finished(after).phase == RECEIVED


@pytest.mark.parametrize("taken", [True, False])
def test_a_finished_one_is_remembered_until_the_store_has_taken_it(computer: Computer, taken: bool) -> None:
    before = computer.downloader()
    before.start(computer.publish())
    received = finished(before)
    if taken:
        (computer.waiting / "toy.gguf").unlink()
    after = computer.downloader()
    assert after.state() == read_state(computer.notes) == (State() if taken else received)


# ---------------------------------------------------------------------------------------------- the note while it works
@pytest.mark.skipif(os.name != "posix", reason="elsewhere a file that is being read cannot be replaced")
def test_the_note_can_be_read_at_every_moment(computer: Computer, downloader: Downloader) -> None:
    write_state(computer.notes, State(), lasting=False)
    computer.hub.always[CONTENT] = computer.hub.break_after(200_000)
    seen: list[State] = []
    downloader.start(computer.publish())
    while downloader.busy():
        assert (computer.notes / STATE).read_bytes().endswith(b"}")
        seen.append(read_state(computer.notes))
    assert {state.phase for state in seen} <= {DOWNLOADING, RECEIVED} and len(seen) > 10
    assert [state.received_bytes for state in seen] == sorted(state.received_bytes for state in seen)


def test_the_note_is_not_written_more_often_than_somebody_can_read(
    computer: Computer, downloader: Downloader, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "TOLD", 3600.0)
    written: list[tuple[str, bool]] = []
    monkeypatch.setattr(module, "write_state", lambda _folder, state, lasting: written.append((state.phase, lasting)))
    downloader.start(computer.publish())
    finished(downloader)
    assert written == [(DOWNLOADING, True), (RECEIVED, True)], "the begin and the end, and both for good"

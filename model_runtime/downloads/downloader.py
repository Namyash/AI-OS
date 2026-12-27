"""Fetches one file at a time: from its beginning, or from where an earlier attempt broke off.

What the hub said about the file when it was shown to the person (its exact version, its size, its checksum) is what has
to come in. Whatever else comes is thrown away. However often it breaks off, the checksum is that of the whole file.
"""

from __future__ import annotations

import errno
import logging
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from time import monotonic

from helper_service import errors
from helper_service.errors import HelperError
from model_runtime.downloads.folder import CHUNK, Part, WaitingFolder
from model_runtime.downloads.hub import CHECKSUM, GATED, Hub, Wanted, another_file
from model_runtime.downloads.internet import NO_CONNECTION, HubError, Stopped, Wait
from model_runtime.downloads.rules import objection, room_needed
from model_runtime.downloads.state import (
    DOWNLOADING,
    FAILED,
    IDLE,
    RECEIVED,
    STOPPED,
    State,
    interrupted,
    read_state,
    write_state,
)
from model_runtime.store.folder import name_for

# Seconds.
ANSWERING = 20.0  # that the hub has until the file begins
STALLED = 30.0  # without a single byte: then the connection is broken, whatever it says itself
PAUSES = (1.0, 2.0, 5.0, 10.0, 20.0, 30.0)  # before each new attempt. When all are used up it gives up
FIRST_ANSWER = 3.0  # that whoever starts it waits for the outcome of the first attempt, often why it cannot be had
STOPPING = 10.0  # that a stop may take: an attempt to connect cannot be broken off
TOLD = 1.0  # between two notes of how far it is

ENOUGH = 1024**2  # bytes that have to come in between two breaks. With fewer it is an attempt that has failed
# Slower than this is no download any more, but a connection that somebody keeps open: bytes, and the seconds for them.
SLOWEST, MEASURED = 60 * 1024, 60.0

KEPT = "What has come in is kept: start it again, and it goes on from there."


class Downloader:
    """``folder``: where the state is written down (state.py)."""

    def __init__(self, hub: Hub, waiting: WaitingFolder, folder: Path, log: logging.Logger) -> None:
        self._hub, self._waiting, self._folder, self._log = hub, waiting, folder, log
        self._stop = threading.Event()
        self._ending = False
        self._answered = threading.Event()
        self._fetching: threading.Thread | None = None
        self._told = 0.0
        self._state = read_state(folder)
        if self._state.phase == DOWNLOADING:  # the last time ended before the end could be written down
            path = name_for(self._state.file)
            complete = waiting.holds(path)  # it only gets this name when its checksum is right
            self._tell(self._received(path) if complete else interrupted(self._state))
        elif self._state.phase == RECEIVED and not waiting.holds(self._state.path):  # the store has taken it
            self._tell(State())

    def state(self) -> State:
        return self._state

    def busy(self) -> bool:
        return self._fetching is not None and self._fetching.is_alive()

    def start(self, wanted: Wanted) -> None:
        """Begin with this file, or go on with it. ``HelperError`` when it cannot be fetched."""
        if self.busy():
            raise HelperError(errors.WRONG_PHASE, "a model is being downloaded")
        if self._state.phase == RECEIVED and self._waiting.holds(self._state.path):
            raise HelperError(errors.WRONG_PHASE, "a download is waiting to be brought in")
        here = min(self._waiting.size_of(wanted.sha256), wanted.size_bytes)
        found = objection(wanted.file, wanted.size_bytes, self._waiting.room(wanted.sha256), here)
        if found is not None:
            raise HelperError(errors.REFUSED, found[1], found[0])
        before = self._state
        self._stop.clear()
        self._answered.clear()
        self._tell(State(DOWNLOADING, wanted.repository, wanted.file, wanted.size_bytes, here, sha256=wanted.sha256))
        self._fetching = threading.Thread(target=self._fetch, args=(wanted,), name="download", daemon=True)
        try:
            self._fetching.start()
        except BaseException:  # nobody would ever end what has not begun
            self._tell(before)
            raise
        self._answered.wait(FIRST_ANSWER)
        if self._state.reason == GATED:  # it has not begun at all, so nothing has failed either
            message = self._state.message
            self._tell(before)
            raise HelperError(errors.REFUSED, message, GATED)

    def cancel(self) -> None:
        """Stop, and delete what has come in, also what is left of a download that broke off."""
        if not self._halt():
            raise HelperError(errors.UNAVAILABLE, "The download is still being stopped. Try again in a moment.")
        if self._state.phase != IDLE:
            self._waiting.clear()
            self._tell(replace(self._state, phase=STOPPED, received_bytes=0, reason=None, message="", path=None))

    def close(self) -> None:
        """The service ends. What has come in stays."""
        self._ending = True
        self._halt()

    def _halt(self) -> bool:
        """Whether it has stopped."""
        self._stop.set()
        if self._fetching is not None:
            self._fetching.join(STOPPING)
        return not self.busy()

    def _tell(self, state: State, *, lasting: bool = True) -> None:
        """Remember it, and write it down: always when it has begun or ended, and now and then in between."""
        self._state = state
        if lasting or monotonic() >= self._told + TOLD:
            try:
                write_state(self._folder, state, lasting=lasting)
            except OSError as error:  # no reason to give up. Whoever reads it finds the one before
                self._log.error("the state could not be written down: %s", error.strerror)
            self._told = monotonic()

    # ---------------------------------------------------------------------------------------- in a thread of its own
    def _fetch(self, wanted: Wanted) -> None:
        try:
            end = self._receive(wanted)
        except Stopped:
            end = interrupted(self._state) if self._ending else replace(self._state, phase=STOPPED, message="")
        except HubError as error:
            end = self._failed(error.reason, str(error))
        except OSError as error:  # what goes wrong on the way is a HubError, so this is the disk
            self._log.error("a download could not be written: %s", error.strerror)
            full = error.errno in (errno.ENOSPC, errno.EDQUOT)
            no_room = ("no-room", "There is not enough room on the disk any more.")
            end = self._failed(*(no_room if full else ("internal", "The download could not be written to the disk.")))
        except Exception:  # the end has to be told whatever happens: the page would wait for it without end
            self._log.exception("a download failed unexpectedly")
            end = self._failed("internal", "Something went wrong during the download.")
        if end.phase != RECEIVED and end.reason != NO_CONNECTION:
            end = self._without_the_part(wanted, end)
        self._log.info("the download has ended: %s", end.reason or end.phase)
        self._tell(end)
        self._answered.set()

    def _failed(self, reason: str, message: str) -> State:
        return replace(self._state, phase=FAILED, reason=reason, message=message)

    def _without_the_part(self, wanted: Wanted, end: State) -> State:
        try:
            self._waiting.drop(wanted.sha256)
        except OSError as error:
            self._log.error("what is left of a download could not be deleted: %s", error.strerror)
        return replace(end, received_bytes=0)

    def _still_wanted(self) -> None:
        if self._stop.is_set():
            raise Stopped

    def _receive(self, wanted: Wanted) -> State:
        with self._waiting.open(wanted.sha256) as part:
            part.read_again(wanted.size_bytes, self._still_wanted)
            self._go_on_until_all_is_here(wanted, part)
            part.save()
        if part.checksum != wanted.sha256:
            message = "The file is damaged: its checksum is not the one that huggingface.co names. It was not kept."
            raise HubError(CHECKSUM, message)
        path = name_for(wanted.file)
        self._waiting.accept(wanted.sha256, path)
        return self._received(path)

    def _received(self, path: str) -> State:
        return replace(self._state, phase=RECEIVED, received_bytes=self._state.size_bytes, message="", path=path)

    def _go_on_until_all_is_here(self, wanted: Wanted, part: Part) -> None:
        """Again and again from where it broke off, as long as something comes of it."""
        failed, here = 0, part.size
        while part.size < wanted.size_bytes:
            try:
                self._go_on(wanted, part)
            except HubError as error:
                if not error.passing:
                    raise
                failed, here = (0 if part.size - here >= ENOUGH else failed), part.size
                if failed == len(PAUSES):
                    raise HubError(NO_CONNECTION, f"{error} {KEPT}") from error
                self._log.info("the connection broke, attempt %d of %d follows", failed + 1, len(PAUSES))
                self._tell(replace(self._state, message=f"{error} It is tried again."), lasting=False)
                self._answered.set()  # whoever has started it can be told that much
                if self._stop.wait(PAUSES[failed]):
                    raise Stopped from error
                failed += 1

    def _go_on(self, wanted: Wanted, part: Part) -> None:
        """Ask for what is missing, and take it for as long as it comes."""
        wait = Wait(monotonic() + ANSWERING, self._stop)
        answer, begins = self._hub.content(wanted, part.size, wait)
        with answer:
            self._answered.set()
            self._waiting.clear(but=wanted.sha256)  # only now: this one is really coming
            if begins != part.size:  # it can only begin with the first byte, so what is here is not needed
                part.begin_again()
            slow = _Pace()
            while part.size < wanted.size_bytes:
                wait.until = monotonic() + STALLED
                piece = answer.piece(min(CHUNK, wanted.size_bytes - part.size))
                if not piece:
                    raise HubError(NO_CONNECTION, "The connection to huggingface.co broke.", passing=True)
                slow.came(len(piece))
                if part.append(piece) and room_needed(wanted.size_bytes, part.size) > self._waiting.room(wanted.sha256):
                    raise OSError(errno.ENOSPC, "others need the room")
                self._tell(replace(self._state, received_bytes=part.size, message=""), lasting=False)
            wait.until = monotonic() + STALLED
            if answer.piece(1):
                raise another_file()


class _Pace:
    """Notices when so little comes in that it would never end."""

    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self._clock, self._since, self._bytes = clock, clock(), 0

    def came(self, size: int) -> None:
        self._bytes += size
        if self._clock() - self._since >= MEASURED:
            if self._bytes < SLOWEST:
                raise HubError(NO_CONNECTION, "The connection to huggingface.co is too slow.", passing=True)
            self._since, self._bytes = self._clock(), 0

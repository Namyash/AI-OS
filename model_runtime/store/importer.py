"""Brings one model at a time into the folder, from a disc or from the waiting downloads: checks it, copies it, and
compares the checksum."""

from __future__ import annotations

import errno
import hashlib
import logging
import os
import threading
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from helper_service import errors
from helper_service.errors import HelperError
from model_runtime.store.disc import Disc, DiscError, DiscFile
from model_runtime.store.drives import Drives, checksums
from model_runtime.store.folder import Folder, name_for
from model_runtime.store.waiting import Waiting

IDLE, COPYING, DONE, FAILED, STOPPED = "idle", "copying", "done", "failed", "stopped"
CHUNK = 4 * 1024**2
# So often what was written goes to the disk. Otherwise gigabytes wait in the memory, and everything else has to wait
# when the system writes them all at once.
WRITTEN_AT_ONCE = 64 * 1024**2


@dataclass(frozen=True, slots=True)
class State:
    """How far it is, as it is sent to the page."""

    phase: str = IDLE
    name: str = ""  # what the model is called
    file: str = ""  # and its file, here
    size_bytes: int = 0
    copied_bytes: int = 0
    compared: bool = False  # whether the disc said what the checksum has to be
    reason: str | None = None  # why it failed: for programs, and for a person
    message: str = ""


class Importer:
    def __init__(self, drives: Drives, folder: Folder, waiting: Path, log: logging.Logger) -> None:
        self._drives, self._folder, self._waiting, self._log = drives, folder, waiting, log
        self._state = State()
        self._stop = threading.Event()
        self._copying: threading.Thread | None = None
        try:
            folder.discard()  # what is left when the power failed in the middle of it
        except OSError as error:  # a reason to say so, and none to be of no use at all
            log.error("what was left half copied could not be removed: %s", error.strerror)

    def state(self) -> dict[str, object]:
        return asdict(self._state)

    def start(self, drive: str, path: str, size_bytes: int) -> None:
        """Begin with this file of a disc, as it was shown. ``HelperError`` when it cannot be brought in."""
        self._begin(lambda: self._drives.open(drive), lambda file: (file.path, file.size) == (path, size_bytes))

    def take(self, name: str, checksum: str | None) -> None:
        """Begin with a finished download. ``checksum``: what it has to be, where that is known."""
        self._begin(lambda: Waiting(self._waiting, name), lambda _file: True, {checksum} if checksum else set())

    def _begin(
        self,
        open_source: Callable[[], Disc | Waiting],
        is_wanted: Callable[[DiscFile], bool],
        expected: Collection[str] = (),
    ) -> None:
        if self._state.phase == COPYING:
            raise HelperError(errors.WRONG_PHASE, "a model is being brought in")
        try:
            disc = open_source()
        except DiscError as error:
            raise HelperError(errors.REFUSED, str(error), error.reason) from None
        before = self._state
        try:
            file, name = self._find(disc, is_wanted)
            self._stop.clear()
            self._state = State(COPYING, name, name_for(file.path), file.size)
            copying = threading.Thread(target=self._bring, args=(disc, file, expected), name="import", daemon=True)
            copying.start()
            self._copying = copying
        except BaseException:  # nobody would ever end what has not begun
            self._state = before
            disc.close()
            raise

    def _find(self, disc: Disc | Waiting, is_wanted: Callable[[DiscFile], bool]) -> tuple[DiscFile, str]:
        """The file and what it calls itself."""
        file = next(filter(is_wanted, disc.files), None)
        if file is None:
            raise HelperError(errors.REFUSED, "This file is not on the disc any more. Look again.", "changed")
        found = self._drives.look_at(disc, file)
        if found.reason is not None:
            raise HelperError(errors.REFUSED, found.message, found.reason)
        return file, found.name

    def cancel(self) -> None:
        """Stop, and wait until it has. What was copied so far is gone then."""
        self._stop.set()
        if self._copying is not None:
            self._copying.join()

    # ---------------------------------------------------------------------------------------- in a thread of its own
    def _bring(self, disc: Disc | Waiting, file: DiscFile, expected: Collection[str]) -> None:
        try:
            try:
                with disc:
                    end = self._copy(disc, file, expected)
            finally:
                self._folder.discard()
        except DiscError as error:
            end = self._failed(error.reason, str(error))
        except OSError as error:
            self._log.error("a model could not be written: %s", error.strerror)
            full = error.errno in (errno.ENOSPC, errno.EDQUOT)
            what = ("no-room", "The disk is full.") if full else ("not-written", "The model could not be written.")
            end = self._failed(*what)
        except Exception:  # the end has to be told whatever happens: the page would wait for it without end
            self._log.exception("bringing in a model failed unexpectedly")
            end = self._failed("internal", "Something went wrong while the model was being brought in.")
        self._log.info("bringing in %s: %s", end.file, end.reason or end.phase)
        self._state = end

    def _failed(self, reason: str, message: str) -> State:
        return replace(self._state, phase=FAILED, reason=reason, message=message)

    def _copy(self, disc: Disc | Waiting, file: DiscFile, also_expected: Collection[str]) -> State:
        expected, digest, waiting = checksums(disc, file).union(also_expected), hashlib.sha256(), 0
        with disc.open(file) as source, self._folder.receive() as target:
            while chunk := source.read(CHUNK):
                if self._stop.is_set():
                    return replace(self._state, phase=STOPPED)
                target.write(chunk)
                digest.update(chunk)
                waiting += len(chunk)
                if waiting >= WRITTEN_AT_ONCE:
                    target.flush()
                    os.fsync(target.fileno())
                    waiting = 0
                self._state = replace(self._state, copied_bytes=self._state.copied_bytes + len(chunk))
            target.flush()
            os.fsync(target.fileno())
        if expected - {digest.hexdigest()}:
            return self._failed("checksum", "The file is damaged: its checksum is not the one on the disc.")
        self._folder.accept(self._state.file, digest.hexdigest())
        return replace(self._state, phase=DONE, compared=bool(expected))

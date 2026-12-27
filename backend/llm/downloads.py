"""The download of a model, as far as it is the backend's business: how far it is, what can be said about a file before
it is fetched, and the way of a finished one to the model store.

Another service fetches it (model_runtime/downloads). Asking that one opens the firewall, so how far it is comes from
the note it writes down.
"""

from __future__ import annotations

import logging
import shutil
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from time import monotonic

from backend.core.helper import Helper, HelperAbsent, HelperRefusal, HelperUnreachable
from model_runtime.downloads.internet import NO_CONNECTION
from model_runtime.downloads.rules import objection
from model_runtime.downloads.state import DOWNLOADING, FAILED, RECEIVED, STATE, State, seen_from_outside
from model_runtime.manager.fit import GIB
from model_runtime.manager.machine import Machine, MachineError, read_machine
from model_runtime.store.folder import KEPT_FREE, name_for

LOOK_EVERY = 3.0  # seconds: so long a finished download waits at most
TRY_AGAIN = 30.0  # seconds, when the store did not answer properly
MOST_LOOKS = 5  # at a note that changes all the time. The service writes it once a second, so more is none of ours
# What a model needs beside its file, roughly: room for the conversation and for working. More can only be said with the
# file (model_runtime/manager/fit.py).
BESIDE_THE_FILE = GIB

logger = logging.getLogger(__name__)


class Downloads:
    """``note``: the folder with the note of the service. ``models``: the folder of the store, which takes what is
    finished."""

    def __init__(self, note: Path, models: Path, store: Helper, machine: Callable[[], Machine] = read_machine) -> None:
        self._note, self._models, self._store, self._machine = note, models, store, machine
        self._end = threading.Event()
        # Each finished download has a mark, the moment it was noted. Here is which one the store has begun to take,
        # which one it will not be asked about again, and what it said against that one.
        self._given = self._over = 0
        self._refusal: HelperRefusal | None = None
        self._not_before = 0.0

    # ---------------------------------------------------------------------------------------------- how far it is
    def state(self) -> State:
        """The last download that was allowed."""
        state, mark = self._look()
        if state.phase != RECEIVED or mark != self._over:
            return state
        if self._refusal is not None:
            reason = self._refusal.reason or "internal"
            return replace(
                state, phase=FAILED, received_bytes=0, reason=reason, message=self._refusal.message, path=None
            )
        # It was finished and taken before this program started, and nobody knows any more what became of it.
        return state if mark == self._given else State()

    def has_something_to_stop(self) -> bool:
        """Whether one is running, or something of one lies on the disk."""
        state = self.state()
        kept = state.phase == FAILED and state.reason == NO_CONNECTION
        return kept or state.phase == DOWNLOADING or (state.phase == RECEIVED and self._look()[1] != self._over)

    def _look(self) -> tuple[State, int]:
        """The note, and its mark. They belong together only when nobody has written in between."""
        for _ in range(MOST_LOOKS):
            mark = self._mark()
            state = seen_from_outside(self._note)
            if self._mark() == mark:
                break
        return state, mark

    def _mark(self) -> int:
        try:
            return (self._note / STATE).lstat().st_mtime_ns
        except OSError:  # there was no download yet
            return 0

    # ---------------------------------------------------------------------------------------------- before it begins
    def judge(self, file: str, size: int) -> tuple[str | None, str]:
        """Why this file cannot be fetched; or no reason, and how its size compares with the free memory."""
        if (self._models / name_for(file)).is_file():
            return "already-there", "A model with this file name is here already."
        found = objection(file, size, self._room())
        return found if found is not None else (None, self._compared_with_the_memory(size))

    def _room(self) -> int:
        try:
            return shutil.disk_usage(self._models).free - KEPT_FREE
        except OSError:  # the service looks again before it begins, and it is the one that decides
            return 2**63

    def _compared_with_the_memory(self, size: int) -> str:
        try:
            free = self._machine().available
        except MachineError:
            return ""
        numbers = f"its file has {size / GIB:.1f} GiB, and {free / GIB:.1f} GiB of memory are free"
        if size > free:
            return f"This model is too large for this computer: {numbers}."
        if size + BESIDE_THE_FILE > free:
            return f"This model may be too large, because it needs more than its size: {numbers}."
        return f"This model should fit: {numbers}."

    # ---------------------------------------------------------------------------------------------- to the store
    def begin(self) -> None:
        """Look now and then whether something is finished, also when no page is open, until ``end``."""
        threading.Thread(target=self._watch, name="hand-over", daemon=True).start()

    def end(self) -> None:
        self._end.set()

    def _watch(self) -> None:
        while not self._end.wait(LOOK_EVERY):
            try:
                self.hand_over()
            except Exception:  # a mistake of ours must not be the end of it: gigabytes would lie there for nothing
                logger.exception("a finished download could not be handed over")

    def hand_over(self) -> None:
        """Offer a finished download to the store, again and again until the store says that it is gone.

        The store deletes it when it is done with it, in whatever way. So as long as it is there, the store has not
        begun yet, or was interrupted.
        """
        state, mark = self._look()
        if state.phase != RECEIVED or state.path is None or mark == self._over or monotonic() < self._not_before:
            return
        try:
            if self._store.call("state").get("phase") == "copying":  # this one or another: later
                return
            self._store.call("take", file=state.path, sha256=state.sha256 or None)
        except HelperRefusal as refusal:
            self._refused(mark, refusal)
        except (HelperAbsent, HelperUnreachable):
            logger.error("the model store did not answer, so a finished download has to wait")
            self._not_before = monotonic() + TRY_AGAIN
        else:
            logger.info("a finished download was given to the model store")
            self._given = mark

    def _refused(self, mark: int, refusal: HelperRefusal) -> None:
        if refusal.code == "wrong-phase":  # it has just begun with another one
            return
        if refusal.code != "refused":
            logger.error("the model store could not take a finished download", extra={"code": refusal.code})
            self._not_before = monotonic() + TRY_AGAIN
            return
        gone = refusal.reason == "changed"
        self._refusal = None if gone else refusal
        self._over = mark
        logger.info("a finished download is done with", extra={"reason": refusal.reason})

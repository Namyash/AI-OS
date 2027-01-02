"""Whose turn it is at the model. There is one model and one processor for it, so it does one thing at a time: first
what a person wants, and in between what the system does by itself, which gives way at once.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from backend.core.errors import AssistantBusy

# What gives way is over in a moment. This limit is for the case that it hangs.
GIVE_WAY_SECONDS = 10.0


class Turn:
    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._taken = False
        self._give_way: Callable[[], None] | None = None  # while the system has it: what ends that

    def take(self) -> None:
        """For a person. ``AssistantBusy`` when another one has it."""
        with self._changed:
            if self._give_way is not None:
                self._give_way()
                self._changed.wait_for(lambda: self._give_way is None, GIVE_WAY_SECONDS)
            if self._taken:
                raise AssistantBusy
            self._taken = True

    def take_aside(self, give_way: Callable[[], None]) -> bool:
        """For what the system does by itself. False when somebody else has it. ``give_way`` is called, from another
        thread, as soon as a person wants it; then it has to be given back soon."""
        with self._changed:
            if self._taken:
                return False
            self._taken, self._give_way = True, give_way
            return True

    def give_back(self) -> None:
        with self._changed:
            self._taken, self._give_way = False, None
            self._changed.notify_all()

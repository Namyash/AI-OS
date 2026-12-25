"""Progress events: one JSON object per line on stdout (the contract of INSTALLER_DESIGN.md).

``{"event": "plan", "steps": [...]}`` first, naming every step in the order they will run (so a front end can show
progress without carrying its own copy of the list), then ``{"event": "step", "name": ..., "state":
"start|done|failed", "detail": ...}`` as steps run and a final ``{"event": "result", "ok": ..., "error": ...}``.
Text is redacted before it is written, so an event can never carry a secret even if a message was built carelessly.

When the reader goes away (the helper stopped, a pipe closed), the first event that cannot be written raises
``ProgressLost``, which fails the step like any other error. Everything after that is dropped in silence: the roll-back
reports its progress too, and it has to run whether or not anybody is left to read about it.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Sequence
from typing import Literal, TextIO

from installer.errors import ProgressLost
from installer.log import redact

_MAX_TEXT = 2000
StepState = Literal["start", "done", "failed"]


class EventSink:
    def __init__(self, stream: TextIO) -> None:
        self._stream = stream
        self._lost = False

    def plan(self, names: Sequence[str]) -> None:
        self._write({"event": "plan", "steps": [self._text(name) for name in names]})

    def step(self, name: str, state: StepState, detail: str = "") -> None:
        self._write({"event": "step", "name": name, "state": state, "detail": self._text(detail)})

    def result(self, ok: bool, error: str = "") -> None:
        """The last event. Never raises: how the run ended is decided, whether or not anybody hears about it."""
        with contextlib.suppress(ProgressLost):
            self._write({"event": "result", "ok": ok, "error": self._text(error)})

    @staticmethod
    def _text(text: str) -> str:
        return redact(text)[:_MAX_TEXT]

    def _write(self, event: dict[str, object]) -> None:
        if self._lost:
            return
        try:
            self._stream.write(json.dumps(event, separators=(",", ":")) + "\n")
            self._stream.flush()
        except (OSError, ValueError) as exc:  # a broken pipe, or a stream that is already closed
            self._lost = True
            raise ProgressLost(f"nobody reads the installer's progress any more ({type(exc).__name__})") from None

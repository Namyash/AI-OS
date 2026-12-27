"""How far the download is, in a file: whoever wants to know can read it, and need not start the service for it.
Starting it opens the firewall.

The file is replaced and never changed, so whoever reads it finds the old one or the new one, and always all of it.

The backend reads it, and the account that writes it talks to strangers: see plain_file.py.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

from model_runtime.downloads.internet import NO_CONNECTION
from model_runtime.plain_file import open_plain

try:
    import fcntl
except ImportError:  # a system that is only used to work on this program
    fcntl = None  # type: ignore[assignment]

IDLE, DOWNLOADING, RECEIVED, FAILED, STOPPED = "idle", "downloading", "received", "failed", "stopped"
PHASES = frozenset({IDLE, DOWNLOADING, RECEIVED, FAILED, STOPPED})
STATE, RUNNING = "state.json", "running"
LARGEST = 64 * 1024  # bytes that are read of it
INTERRUPTED = "The download was interrupted. What has come in is kept: start it again, and it goes on from there."


@dataclass(frozen=True, slots=True)
class State:
    phase: str = IDLE
    repository: str = ""
    file: str = ""  # as the hub calls it
    size_bytes: int = 0
    received_bytes: int = 0
    reason: str | None = None  # why it failed: for programs, and for a person
    message: str = ""
    path: str | None = None  # what the received file is called here
    sha256: str = ""  # what its checksum is. The store compares its own copy with it


def interrupted(state: State) -> State:
    return replace(state, phase=FAILED, reason=NO_CONNECTION, message=INTERRUPTED)


def write_state(folder: Path, state: State, *, lasting: bool) -> None:
    """``lasting``: it is still there when the power fails in the next moment."""
    new = folder / f".{STATE}"
    with new.open("wb") as file:
        file.write(json.dumps(asdict(state)).encode("ascii"))
        file.flush()
        if lasting:
            os.fsync(file.fileno())
    new.chmod(0o640)
    new.replace(folder / STATE)
    if lasting:
        remember(folder)


def read_state(folder: Path) -> State:
    """What the service has written; ``idle`` when it has not, or when that cannot be understood."""
    try:
        with open_plain(folder / STATE) as file:
            said = json.loads(file.read(LARGEST))
        state = State(**{field.name: said[field.name] for field in fields(State)})
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return State()
    return state if _is_sound(state) else State()


def seen_from_outside(folder: Path) -> State:
    """The same for somebody who is not the service. It can have ended without being able to write that down."""
    state = read_state(folder)
    return interrupted(state) if state.phase == DOWNLOADING and not _is_running(folder) else state


def _is_sound(state: State) -> bool:
    texts = (state.phase, state.repository, state.file, state.message, state.sha256)
    numbers = (state.size_bytes, state.received_bytes)
    return (
        all(isinstance(value, str) for value in texts)
        and state.phase in PHASES
        and all(isinstance(value, int) and not isinstance(value, bool) and value >= 0 for value in numbers)
        and all(value is None or isinstance(value, str) for value in (state.reason, state.path))
    )


class Running:
    """Held by the service for as long as it lives. Whatever ends it, the kernel gives the lock back in that moment."""

    def __init__(self, folder: Path) -> None:
        self._file = (folder / RUNNING).open("ab")
        (folder / RUNNING).chmod(0o640)
        if fcntl is not None:
            fcntl.flock(self._file, fcntl.LOCK_EX)

    def close(self) -> None:
        self._file.close()


def _is_running(folder: Path) -> bool:
    try:
        with open_plain(folder / RUNNING) as file:
            if fcntl is None:
                return True
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        return False
    return False


def remember(folder: Path) -> None:
    """Without this a new name in a folder can be lost when the power fails."""
    if os.name == "posix":
        opened = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(opened)
        finally:
            os.close(opened)

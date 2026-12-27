"""The waiting folder: what has come in of a file so far, and a finished download until the store has taken it.

A part is named after the checksum that the whole file will have. So it is clear what it belongs to after every
interruption, and no name that strangers have chosen is used for it. The store may write in this folder as well (it
deletes what it has taken), so nothing is opened here that is not a plain file.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import BinaryIO

from model_runtime.downloads.state import remember
from model_runtime.plain_file import open_plain
from model_runtime.store.folder import KEPT_FREE

PART = ".part"
CHUNK = 1024**2
# So often what was written goes to the disk. Otherwise gigabytes wait in the memory, and everything else has to wait
# when the system writes them all at once.
WRITTEN_AT_ONCE = 64 * 1024**2


class Part:
    """The beginning of a file, and its checksum so far."""

    def __init__(self, file: BinaryIO) -> None:
        self._file, self._digest = file, hashlib.sha256()
        self.size, self._waiting = 0, 0

    def __enter__(self) -> Part:
        return self

    def __exit__(self, *_error: object) -> None:
        self._file.close()

    @property
    def checksum(self) -> str:
        return self._digest.hexdigest()

    def read_again(self, most: int, go_on: Callable[[], None]) -> None:
        """Calculate the checksum of what is here. ``most``: how long the file is; what lies behind that is cut off.
        ``go_on`` is asked now and then, and raises when it is no longer wanted."""
        while piece := self._file.read(min(CHUNK, most - self.size)):
            go_on()
            self._digest.update(piece)
            self.size += len(piece)
        self._file.truncate(self.size)
        self._file.seek(self.size)

    def begin_again(self) -> None:
        self._file.seek(0)
        self._file.truncate()
        self._digest, self.size, self._waiting = hashlib.sha256(), 0, 0

    def append(self, piece: bytes) -> bool:
        """Whether it was time to write everything to the disk."""
        self._file.write(piece)
        self._digest.update(piece)
        self.size += len(piece)
        self._waiting += len(piece)
        if self._waiting < WRITTEN_AT_ONCE:
            return False
        self.save()
        return True

    def save(self) -> None:
        self._file.flush()
        os.fsync(self._file.fileno())
        self._waiting = 0


class WaitingFolder:
    def __init__(self, path: Path) -> None:
        self._path = path

    def _others(self, sha256: str) -> Iterator[os.DirEntry[str]]:
        """Everything but the part of this file: what is left of other downloads."""
        with os.scandir(self._path) as entries:
            yield from (
                entry for entry in entries if entry.name != sha256 + PART and not entry.is_dir(follow_symlinks=False)
            )

    def room(self, sha256: str = "") -> int:
        """How much may still be written. What is left of others counts as free, because it is deleted first."""
        left_over = sum(entry.stat(follow_symlinks=False).st_size for entry in self._others(sha256))
        return shutil.disk_usage(self._path).free + left_over - KEPT_FREE

    def size_of(self, sha256: str) -> int:
        """How much of this file is here."""
        try:
            return (self._path / (sha256 + PART)).lstat().st_size
        except FileNotFoundError:
            return 0

    def holds(self, name: str | None) -> bool:
        return name is not None and (self._path / name).is_file()

    def open(self, sha256: str) -> Part:
        """What is here of this file, which can be nothing. Nobody else can read it."""
        return Part(open_plain(self._path / (sha256 + PART), os.O_RDWR | os.O_CREAT, "r+b"))

    def accept(self, sha256: str, name: str) -> None:
        """It is complete, and gets its name. The folder's group, that of the store, may read it."""
        part = self._path / (sha256 + PART)
        part.chmod(0o640)
        part.replace(self._path / name)
        remember(self._path)

    def drop(self, sha256: str) -> None:
        """Delete what is here of this file."""
        (self._path / (sha256 + PART)).unlink(missing_ok=True)

    def clear(self, but: str = "") -> None:
        """Delete everything, or everything but the part of one file."""
        for entry in list(self._others(but)):
            Path(entry.path).unlink(missing_ok=True)

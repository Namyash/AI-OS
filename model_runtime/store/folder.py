"""The folder the models lie in. Nobody else writes here; the engine and the backend only read.

The engine takes every file whose name ends in ``.gguf`` for a model. So a file that is not checked yet has another
name, and gets its own only when it is complete: in one step, so that nobody ever sees half a model.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import BinaryIO

from model_runtime.manager.checksum_list import LIST, read_list, write_list

ENDING = ".gguf"
# The one file that is on its way in. The engine passes over it, and there must be no folder in here that it cannot
# read: it would not start any more (llama.cpp, common/preset.cpp).
INCOMING = ".incoming"
# So much of the disk stays free: conversations are written there as well, and a full disk stops everything.
KEPT_FREE = 1024**3
LONGEST_NAME = 100
MODEL_FILE = re.compile(rf"[A-Za-z0-9][A-Za-z0-9._-]{{0,{LONGEST_NAME - 1}}}{re.escape(ENDING)}")

_USUAL_ENDING = re.compile(r"\.gguf?$", re.IGNORECASE)  # on the oldest kind of disc an ending has three letters
# Under these names the engine expects what belongs to a model but is none: the part that looks at pictures, and helpers
# that make a model faster (llama.cpp, common/download.cpp). In here it passes over such files (common/preset.cpp).
_COMPANIONS = re.compile(r"mmproj|^(?:mtp|dspark|dflash|eagle3)(?:-|$)", re.IGNORECASE)


def _called(path: str) -> str:
    return _USUAL_ENDING.sub("", path.rpartition("/")[2])


def is_companion(path: str) -> bool:
    """Whether the name of this file says that it belongs to a model but is none."""
    return _COMPANIONS.search(_called(path)) is not None


def name_for(path: str) -> str:
    """The name a model gets here. ``path``: how it is called on the disc, which can be anything.

    When something of the name has to change, it gets eight characters that belong to the old one: names that were
    different stay different, also where hardly a letter of them can be used.
    """
    there = _called(path)
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", there).replace(ENDING, "-gguf").strip("._-")
    name = _COMPANIONS.sub("model-", name)
    if name != there or not 1 <= len(name) <= LONGEST_NAME:
        mark = hashlib.sha256(there.encode("utf-8", errors="replace")).hexdigest()[:8]
        name = f"{name[: LONGEST_NAME - len(mark) - 1].rstrip('._-') or 'model'}-{mark}"
    return name + ENDING


class Folder:
    def __init__(self, path: Path) -> None:
        self._path = path

    def has(self, name: str) -> bool:
        return MODEL_FILE.fullmatch(name) is not None and (self._path / name).is_file()

    def room(self) -> int:
        """How large a model may be."""
        return max(0, shutil.disk_usage(self._path).free - KEPT_FREE)

    def receive(self) -> BinaryIO:
        """A new, empty file for what is coming in. Nobody but this account can read it."""
        self.discard()
        return open(os.open(self._path / INCOMING, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _BINARY, 0o600), "wb")

    def accept(self, name: str, checksum: str) -> None:
        """What came in is a model from now on. The folder's group, that of the engine, may read it."""
        self._write_list({name: checksum})  # first, so that a model is never here without it
        incoming = self._path / INCOMING
        incoming.chmod(0o640)
        incoming.rename(self._path / name)
        self._remember()

    def discard(self) -> None:
        (self._path / INCOMING).unlink(missing_ok=True)

    def delete(self, name: str) -> None:
        """Afterwards there is no such model. When there was none before, that is as good."""
        if MODEL_FILE.fullmatch(name) is None:
            raise ValueError("this is not the name of a model")
        (self._path / name).unlink(missing_ok=True)
        self._write_list()
        self._remember()

    def _write_list(self, coming: Mapping[str, str] | None = None) -> None:
        """The checksums of all models that are here, and of the one that is about to be."""
        checksums = {}
        with contextlib.suppress(FileNotFoundError):
            listed = read_list((self._path / LIST).read_bytes())
            checksums = {name: checksum for name, checksum in listed if self.has(name)}
        new = self._path / f".{LIST}"
        with new.open("wb") as file:
            file.write(write_list({**checksums, **(coming or {})}))
            file.flush()
            os.fsync(file.fileno())
        new.chmod(0o640)
        new.replace(self._path / LIST)

    def _remember(self) -> None:
        """Without this a change of names can be lost when the power fails."""
        if os.name == "posix":
            folder = os.open(self._path, os.O_RDONLY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)


_BINARY = getattr(os, "O_BINARY", 0)  # Windows would change the line ends otherwise

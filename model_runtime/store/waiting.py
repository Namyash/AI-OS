"""The folder in which finished downloads wait (model_runtime/downloads). To the store each is a disc with one file.

The account that downloads talks to the internet, so what lies here is as strange as a disc: it is looked at, copied and
compared like one, and only plain files are opened.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import BinaryIO

from model_runtime.plain_file import open_plain
from model_runtime.store.disc import DiscError, DiscFile
from model_runtime.store.folder import MODEL_FILE


class Waiting:
    """A finished download, with what the importer needs of a disc."""

    def __init__(self, folder: Path, name: str) -> None:
        if MODEL_FILE.fullmatch(name) is None:
            raise ValueError("this is not the name of a model")
        self._path = folder / name
        with self.open() as file:
            self.files = (DiscFile(name, os.fstat(file.fileno()).st_size, ()),)

    def __enter__(self) -> Waiting:
        return self

    def __exit__(self, *_error: object) -> None:
        self.close()

    def open(self, _file: DiscFile | None = None) -> BinaryIO:
        try:
            return open_plain(self._path)
        except FileNotFoundError as error:
            raise DiscError("changed", "The download is not there any more.") from error
        except OSError as error:
            raise DiscError("unreadable", "The download cannot be read.") from error

    def has_all_of(self, _file: DiscFile) -> bool:
        return True

    def close(self) -> None:
        """However it has ended, nobody waits for this file any more."""
        with contextlib.suppress(OSError):  # then it lies there until the next download
            self._path.unlink()

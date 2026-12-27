"""Reads the files on a disc (a CD or its image, ISO 9660) without the kernel's file system code.

A disc can come from strangers. The kernel reads file systems with full rights, so a disc made for it could take over
everything. This reader is an ordinary program that may do nothing else. It understands what is needed to find files:
folders, files in several pieces (that is how files above 4 GB are stored), and the two usual ways to give them long
names, Rock Ridge (from Unix) and Joliet (from Windows). Every place and length on the disc is compared with its size
before anything is read, and the work ends soon however the disc is made: of one with very many files it sees the first.

The format: https://ecma-international.org/publications-and-standards/standards/ecma-119/
"""

from __future__ import annotations

import io
import os
import re
import struct
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from time import monotonic
from typing import BinaryIO

SECTOR = 2048
# More than a disc with models has, and little enough to be read in a moment. What lies beyond is not looked at.
MAX_ENTRIES = 10_000  # files and folders
MAX_FOLDERS_SIZE = 16 * 1024**2  # of all folders together
MAX_PATH = 500  # letters
PATIENCE = 4.0  # seconds
MAX_PIECES = 4096  # of a file, 4 GB each

_FIRST_DESCRIPTION, _MAX_DESCRIPTIONS = 16, 32
_PLAIN, _WITH_OTHER_NAMES, _NO_MORE = 1, 2, 255
_JOLIET = (b"%/@", b"%/C", b"%/E")
_IS_FOLDER, _GOES_ON = 0x02, 0x80
_VERSION = re.compile(r";\d*$")
_UDF = b"BEA01"  # begins the description of the newer format, which many discs have as well
_TOO_MUCH = "Not all of it was looked at, because it holds so much."
_IN_UDF = "It has a second list of its files, in the format UDF, which cannot be read here."


class DiscError(Exception):
    """There is no disc, or none that can be read. ``reason`` stays the same for programs; the text is for a person."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def _damaged(what: str) -> DiscError:
    return DiscError("damaged", f"The disc is damaged: {what}.")


@dataclass(frozen=True, slots=True)
class DiscFile:
    path: str  # the names of the folders and the file, with "/" between them
    size: int
    pieces: tuple[tuple[int, int], ...]  # (where on the disc, how many bytes)


@dataclass(frozen=True, slots=True)
class _Record:
    """An entry of a folder."""

    name: bytes
    flags: int
    start: int
    size: int
    extra: bytes  # where Rock Ridge has its notes


type Naming = Callable[[_Record], str]


class Disc:
    """What is on a disc. ``DiscError`` when it cannot be read.

    ``files`` begins with those nearest to the first folder. ``unseen`` says why there may be more; mostly it is empty.
    """

    def __init__(self, source: BinaryIO) -> None:
        self._source, self.unseen = source, ""
        self._size = self._drive(lambda: source.seek(0, os.SEEK_END))
        plain, joliet = self._descriptions()
        # As Linux does it: the names of Unix first, then those of Windows, then what the plain format has.
        root = self._root(plain)
        note = self._notes_begin_at(root)
        if note is not None:
            self.label, names = _text(plain[40:72], "ascii"), self._rock_ridge(note)
        elif joliet is not None:
            root, self.label, names = self._root(joliet), _text(joliet[40:72], "utf-16-be"), _joliet_name
        else:
            self.label, names = _text(plain[40:72], "ascii"), _plain_name
        self.files = tuple(self._walk(root, names))

    def __enter__(self) -> Disc:
        return self

    def __exit__(self, *_error: object) -> None:
        self.close()

    def close(self) -> None:
        self._source.close()

    def open(self, file: DiscFile) -> BinaryIO:
        """The content of a file, from its start."""
        return io.BufferedReader(_Content(self, file), buffer_size=64 * 1024)

    def has_all_of(self, file: DiscFile) -> bool:
        """Whether the disc is long enough for it. An image that was not copied to its end is not."""
        return all(start + size <= self._size for start, size in file.pieces)

    def read(self, position: int, size: int) -> bytes:
        """Exactly these bytes of the disc."""
        if position < 0 or size < 0 or position + size > self._size:
            raise _damaged("it says that something lies behind its end")
        self._drive(lambda: self._source.seek(position))
        data = b""
        while len(data) < size:  # a drive may give less than it was asked for
            more = self._drive(lambda: self._source.read(size - len(data)))  # noqa: B023 - it runs at once
            if not more:
                raise _damaged("it ends too early")
            data = data + more if data else more
        return data

    @staticmethod
    def _drive[Result](act: Callable[[], Result]) -> Result:
        """What goes wrong here has to do with the disc, whoever is reading it."""
        try:
            return act()
        except OSError as error:
            raise DiscError("unreadable", "The disc can no longer be read. Is it still in the drive?") from error

    # ------------------------------------------------------------------------------------------ what kind of disc it is
    def _descriptions(self) -> tuple[bytes, bytes | None]:
        """The description of the volume, and the one with the names of Windows, if it has that."""
        plain = joliet = None
        ended = False
        for number in range(_FIRST_DESCRIPTION, _FIRST_DESCRIPTION + _MAX_DESCRIPTIONS):
            if (number + 1) * SECTOR > self._size:
                break
            description = self.read(number * SECTOR, SECTOR)
            if description[1:6] == _UDF:
                self.unseen = _IN_UDF
            if description[1:6] != b"CD001":
                break
            if ended:
                continue
            if description[0] == _PLAIN and plain is None:
                plain = description
            elif description[0] == _WITH_OTHER_NAMES and joliet is None and description[88:91] in _JOLIET:
                joliet = description
            ended = description[0] == _NO_MORE
        if plain is None:
            raise DiscError("other-format", "This disc is not written as an ISO 9660 image, which is the kind needed.")
        if int.from_bytes(plain[128:130], "little") != SECTOR:
            raise DiscError("other-format", "This disc is divided in a way that is not used for data.")
        return plain, joliet

    @staticmethod
    def _root(description: bytes) -> _Record:
        record = _parse(description[156:190])
        if record is None or not record.flags & _IS_FOLDER:
            raise _damaged("its first folder is not one")
        return record

    # ------------------------------------------------------------------------------------------ folders
    def _records(self, folder: _Record) -> Iterator[_Record]:
        """The entries of a folder, the first two of which are the folder itself and the one above it."""
        content = self.read(folder.start * SECTOR, folder.size)
        position = 0
        while position < len(content):
            length = content[position]
            if length == 0:  # an entry never crosses from one sector into the next
                position += SECTOR - position % SECTOR
                continue
            record = _parse(content[position : position + length])
            if record is None:
                raise _damaged("one of its folders has an impossible entry")
            yield record
            position += length

    def _entries(self, folder: _Record) -> Iterator[tuple[_Record, tuple[tuple[int, int], ...]]]:
        """What lies in a folder. A file in several pieces has an entry for each of them; here it is one."""
        pieces: list[tuple[int, int]] = []
        for number, record in enumerate(self._records(folder)):
            if number < 2:
                continue
            pieces.append((record.start * SECTOR, record.size))
            if record.flags & _GOES_ON and not record.flags & _IS_FOLDER:
                if len(pieces) == MAX_PIECES:
                    raise _damaged("one of its files has more pieces than any")
                continue
            yield record, tuple(pieces)
            pieces = []

    def _walk(self, root: _Record, names: Naming) -> Iterator[DiscFile]:
        """Every file, folder after folder, until it is enough."""
        until, size_left, entries = monotonic() + PATIENCE, MAX_FOLDERS_SIZE, 0
        waiting, seen = deque([("", root)]), {root.start}
        while waiting:
            above, folder = waiting.popleft()
            size_left -= folder.size
            if size_left < 0 or monotonic() > until:
                self.unseen = _TOO_MUCH
                return
            for record, pieces in self._entries(folder):
                is_folder = record.flags & _IS_FOLDER
                if is_folder and record.start in seen:  # a circle, or a folder that is there twice
                    continue
                entries += 1
                if entries > MAX_ENTRIES:
                    self.unseen = _TOO_MUCH
                    return
                path = above + names(record)
                if len(path) > MAX_PATH:
                    self.unseen = _TOO_MUCH
                elif is_folder:
                    seen.add(record.start)
                    waiting.append((f"{path}/", record))
                else:
                    yield DiscFile(path, sum(size for _, size in pieces), pieces)

    # ------------------------------------------------------------------------------------------ Rock Ridge
    def _notes_begin_at(self, root: _Record) -> int | None:
        """How many bytes to pass over before the notes of Rock Ridge in every entry; None when the disc has none."""
        first = next(self._records(replace(root, size=min(root.size, SECTOR))), None)
        if first is None:
            raise _damaged("its first folder is empty")
        for skipped in (0, 14):  # 14: discs with notes of their own (CD-ROM XA) in front
            note = first.extra[skipped : skipped + 7]
            if note[:2] == b"SP" and note[4:6] == b"\xbe\xef":
                return note[6]
        return None

    def _rock_ridge(self, skipped: int) -> Naming:
        def name(record: _Record) -> str:
            parts, area, left = [], record.extra[skipped:], 4  # so many times the notes may go on somewhere else
            while area:
                goes_on = b""
                while len(area) >= 4 and 4 <= area[2] <= len(area):
                    kind, note, area = area[:2], area[: area[2]], area[area[2] :]
                    if kind == b"NM" and len(note) > 4 and not note[4] & 0x06:  # not "this folder" or "the one above"
                        parts.append(note[5:])
                    elif kind == b"CE" and len(note) >= 28 and left:
                        sector, offset, size = (struct.unpack_from("<I", note, at)[0] for at in (4, 12, 20))
                        goes_on, left = self.read(sector * SECTOR + offset, min(size, SECTOR)), left - 1
                    elif kind == b"ST":
                        break
                area = goes_on
            return printable(b"".join(parts).decode("utf-8", errors="replace")) if parts else _plain_name(record)

        return name


def _parse(raw: bytes) -> _Record | None:
    if len(raw) < 34 or 33 + raw[32] > len(raw) or raw[32] == 0:
        return None
    extended, start, size = raw[1], int.from_bytes(raw[2:6], "little"), int.from_bytes(raw[10:14], "little")
    if raw[26] or raw[27]:  # a file whose sectors alternate with those of another: for sound and film
        return None
    end = 33 + raw[32] + (1 - raw[32] % 2)
    return _Record(raw[33 : 33 + raw[32]], raw[25], start + extended, size, raw[end:])


def printable(name: str) -> str:
    """A name as it can be shown, and used to say which file is meant. It is never opened as a path."""
    return "".join(letter if letter.isprintable() and letter != "/" else "\N{REPLACEMENT CHARACTER}" for letter in name)


def _text(raw: bytes, encoding: str) -> str:
    return printable(raw.decode(encoding, errors="replace").strip(" \0"))


def _joliet_name(record: _Record) -> str:
    return printable(_VERSION.sub("", record.name.decode("utf-16-be", errors="replace")))


def _plain_name(record: _Record) -> str:
    return printable(_VERSION.sub("", record.name.decode("ascii", errors="replace")).rstrip(".").lower())


class _Content(io.RawIOBase):
    """A file on a disc, put together from its pieces."""

    def __init__(self, disc: Disc, file: DiscFile) -> None:
        super().__init__()
        self._disc, self._file, self._position = disc, file, 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        start = {os.SEEK_SET: 0, os.SEEK_CUR: self._position, os.SEEK_END: self._file.size}[whence]
        self._position = max(0, start + offset)
        return self._position

    def readinto(self, buffer) -> int:  # type: ignore[no-untyped-def] # what a buffer is, only the interpreter knows
        into = self._position
        for start, size in self._file.pieces:
            if into < size:
                data = self._disc.read(start + into, min(len(buffer), size - into))
                buffer[: len(data)] = data
                self._position += len(data)
                return len(data)
            into -= size
        return 0

"""Makes a disc image (``.iso``) out of AI model files, to bring them into the machine without internet.

    python scripts/vm/make_model_disc.py model.gguf --output models.iso

Insert the image into the virtual machine's optical drive; the page "Models" of the system then shows what is on it.
The image also holds the SHA-256 checksum of every file (``SHA256SUMS``), so that the system notices when a file was
damaged on its way. It is a plain ISO 9660 disc with long names (Joliet) that every system can read, and files may be
larger than 4 GB. Any other program that makes such discs will do as well; the checksums are what this one adds.

The image takes as much room as the files. Standard library only; ``write_disc`` is tested in
``model_runtime/tests/test_disc.py``, and other programs read its discs in ``model_runtime/tests/integration``.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import struct
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

SECTOR = 2048
# A piece of a file can say its length with 32 bits, and all but the last have to fill their sectors.
LARGEST_PIECE = 2**32 - SECTOR
CHUNK = 4 * 1024**2
CHECKSUMS = "SHA256SUMS"
LABEL = "MODELS"
# What Joliet leaves room for in the entry of a file, and what it forbids.
LONGEST_NAME = 103
FORBIDDEN = set("*/:;?\\") | {chr(code) for code in range(32)}

_FIRST_FREE = 19  # after the empty start of every disc, the two descriptions of the volume and their end
_FOLDER, _GOES_ON = 0x02, 0x80


class DiscError(ValueError):
    """The disc cannot be made from these files."""


@dataclass
class _Entry:
    name: str
    short_name: str  # for readers that know nothing but the plain format
    size: int
    when: float
    start: int = 0  # sector
    pieces: list[tuple[int, int]] = field(default_factory=list)  # (sector, size)

    def lay_down(self, sector: int) -> int:
        """Take room from this sector on; returns the first one after it."""
        self.start = sector
        left, at = self.size, sector
        while left or not self.pieces:
            size = min(left, LARGEST_PIECE)
            self.pieces.append((at, size))
            left, at = left - size, at + _sectors(size)
        return at


def _sectors(size: int) -> int:
    return math.ceil(size / SECTOR)


def _both(number: int) -> bytes:
    """The format writes numbers twice, for both kinds of processors."""
    return struct.pack("<I", number) + struct.pack(">I", number)


def _both_short(number: int) -> bytes:
    return struct.pack("<H", number) + struct.pack(">H", number)


def _when(seconds: float) -> bytes:
    utc = time.gmtime(max(0, seconds))
    return struct.pack(
        "7B", min(utc.tm_year - 1900, 255), utc.tm_mon, utc.tm_mday, utc.tm_hour, utc.tm_min, utc.tm_sec, 0
    )


def _record(name: bytes, sector: int, size: int, flags: int, when: float) -> bytes:
    body = bytes([0]) + _both(sector) + _both(size) + _when(when) + bytes([flags, 0, 0]) + _both_short(1)
    body += bytes([len(name)]) + name
    body += bytes(1 - len(body) % 2)  # with the length in front of it, a record has an even size
    return bytes([len(body) + 1]) + body


def _folder(entries: Sequence[_Entry], sector: int, encoded: Callable[[_Entry], bytes]) -> bytes:
    """The one folder of the disc. A record never crosses from one sector into the next."""
    size = 0
    folder = b""
    for _ in range(2):  # the folder says how large it is, which is known only after the first time
        records = [_record(name, sector, size, _FOLDER, 0) for name in (b"\0", b"\1")]
        for entry in sorted(entries, key=encoded):
            for at, piece in entry.pieces:
                last = (at, piece) == entry.pieces[-1]
                records.append(_record(encoded(entry), at, piece, 0 if last else _GOES_ON, entry.when))
        folder = b""
        for record in records:
            if len(folder) % SECTOR + len(record) > SECTOR:
                folder += bytes(-len(folder) % SECTOR)
            folder += record
        folder += bytes(-len(folder) % SECTOR)
        size = len(folder)
    return folder


def _paths(sector: int, big_end_first: bool) -> bytes:
    """The table of all folders. There is one."""
    return struct.pack(">BBIH" if big_end_first else "<BBIH", 1, 0, sector, 1) + b"\0\0"


def _description(joliet: bool, sectors: int, paths: int, folder: int, size: int) -> bytes:
    def text(value: str, length: int) -> bytes:
        encoded, blank = (value.encode("utf-16-be"), b"\0 ") if joliet else (value.encode("ascii"), b" ")
        return (encoded + blank * length)[:length]

    volume = struct.pack("B5sBB", 2 if joliet else 1, b"CD001", 1, 0) + text("", 32) + text(LABEL, 32) + bytes(8)
    volume += _both(sectors) + (b"%/E" if joliet else b"").ljust(32, b"\0")
    volume += _both_short(1) + _both_short(1) + _both_short(SECTOR)
    volume += _both(10) + struct.pack("<II", paths, 0) + struct.pack(">II", paths + 1, 0)
    volume += _record(b"\0", folder, size, _FOLDER, 0)
    volume += text("", 128) * 4 + text("", 37) * 3 + (b"0" * 16 + b"\0") * 4 + bytes([1])
    return volume.ljust(SECTOR, b"\0")


def _short_names(names: Sequence[str]) -> list[str]:
    return ["SHA256.SUM;1" if name == CHECKSUMS else f"MODEL{number:03}.GGU;1" for number, name in enumerate(names)]


def _plain(entry: _Entry) -> bytes:
    return entry.short_name.encode("ascii")


def _long(entry: _Entry) -> bytes:
    return f"{entry.name};1".encode("utf-16-be")


def _check(files: Sequence[Path]) -> None:
    if not files:
        raise DiscError("there is no file to put on the disc")
    names = [file.name for file in files]
    for file in files:
        if not file.is_file():
            raise DiscError(f"{file} is not a file")
        if FORBIDDEN & set(file.name) or len(file.name.encode("utf-16-be")) > 2 * LONGEST_NAME:
            raise DiscError(
                f"{file.name!r} cannot be a name on a disc: rename it, with at most {LONGEST_NAME} characters"
            )
    if len({name.casefold() for name in [*names, CHECKSUMS]}) != len(names) + 1:
        raise DiscError("two files have the same name")


def write_disc(
    disc: BinaryIO, files: Sequence[Path], progress: Callable[[str, int, int], None] | None = None
) -> dict[str, str]:
    """Write a disc with these files and their checksums to ``disc``, and return the checksums by name."""
    _check(files)
    names = [CHECKSUMS, *(file.name for file in files)]
    length = sum(64 + 2 + len(file.name.encode("utf-8")) + 1 for file in files)
    sizes = [length, *(file.stat().st_size for file in files)]
    times = [max(file.stat().st_mtime for file in files), *(file.stat().st_mtime for file in files)]
    entries = [_Entry(*facts) for facts in zip(names, _short_names(names), sizes, times, strict=True)]

    # The folders are laid out twice: their size depends only on the number of pieces, their content on where these lie.
    room = [0, 0]
    for _ in range(2):
        folders = [_FIRST_FREE + 4, _FIRST_FREE + 4 + room[0]]
        sector = sum(room) + _FIRST_FREE + 4
        for entry in entries:
            entry.pieces.clear()
            sector = entry.lay_down(sector)
        content = [_folder(entries, at, name) for at, name in zip(folders, (_plain, _long), strict=True)]
        room = [_sectors(len(folder)) for folder in content]

    disc.write(bytes(16 * SECTOR))
    disc.write(_description(False, sector, _FIRST_FREE, folders[0], len(content[0])))
    disc.write(_description(True, sector, _FIRST_FREE + 2, folders[1], len(content[1])))
    disc.write(struct.pack("B5sB", 255, b"CD001", 1).ljust(SECTOR, b"\0"))
    for folder in folders:
        for big_end_first in (False, True):
            disc.write(_paths(folder, big_end_first).ljust(SECTOR, b"\0"))
    disc.write(b"".join(content))

    checksums = {}
    for file, entry in zip(files, entries[1:], strict=True):
        disc.seek(entry.start * SECTOR)
        digest, written = hashlib.sha256(), 0
        with file.open("rb") as source:
            while chunk := source.read(CHUNK):
                disc.write(chunk)
                digest.update(chunk)
                written += len(chunk)
                if progress is not None:
                    progress(file.name, written, entry.size)
        if written != entry.size:
            raise DiscError(f"{file.name} changed while it was being copied")
        checksums[file.name] = digest.hexdigest()
    disc.write(bytes(sector * SECTOR - disc.tell()))
    disc.seek(entries[0].start * SECTOR)
    disc.write("".join(f"{digest}  {name}\n" for name, digest in checksums.items()).encode("utf-8"))
    return checksums


def _show(name: str, written: int, size: int) -> None:
    percent = 100 * written // max(1, size)
    print(f"\r{name}: {percent} %", end="" if written < size else "\n", file=sys.stderr, flush=True)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Makes a disc image out of AI model files.")
    parser.add_argument("files", nargs="+", type=Path, metavar="MODEL", help="a model file (.gguf)")
    parser.add_argument("--output", type=Path, required=True, help="the disc image to write (.iso)")
    options = parser.parse_args(arguments)
    try:
        with options.output.open("xb") as disc:  # never over a file that is already there
            checksums = write_disc(disc, options.files, progress=_show)
    except FileExistsError:
        print(f"{options.output} is already there. Choose another name.", file=sys.stderr)
        return 1
    except (DiscError, OSError) as error:
        options.output.unlink(missing_ok=True)
        print(f"The disc was not made: {error}", file=sys.stderr)
        return 1
    for name, digest in checksums.items():
        print(f"{digest}  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

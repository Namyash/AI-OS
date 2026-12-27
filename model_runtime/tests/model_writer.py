"""Writes model files (GGUF) for the tests.

The values in the head get their type in the file from their type in Python. Weights need not be given: then they are
zeros that take no room on the disk, and the file is as large as with real ones.
"""

from __future__ import annotations

import io
import os
import struct
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

ALIGNMENT = 32
VERSION = 3
# The types of values that are used here, as the file format numbers them.
UINT32, INT32, FLOAT32, BOOL, STRING, ARRAY = 4, 5, 6, 7, 8, 9
# The types of weights: name -> (number in the file, how many weights are packed into one block, bytes of a block).
WEIGHT_TYPES = {
    "F32": (0, 1, 4),
    "F16": (1, 1, 2),
    "Q4_0": (2, 32, 18),
    "Q8_0": (8, 32, 34),
    "Q4_K": (12, 256, 144),
    "Q5_K": (13, 256, 176),
    "Q6_K": (14, 256, 210),
    "MXFP4": (39, 32, 17),
}

type Value = bool | int | float | str | Sequence[bool] | Sequence[int] | Sequence[float] | Sequence[str]


@dataclass(frozen=True)
class Weights:
    """One table of weights. The first number of its shape is the length of a row."""

    name: str
    shape: tuple[int, ...]
    kind: str = "F32"
    data: bytes | None = None  # None: zeros

    @property
    def size(self) -> int:
        _, per_block, block_size = WEIGHT_TYPES[self.kind]
        blocks, rest = divmod(self.shape[0], per_block)
        assert rest == 0, f"a row of {self.name} does not fill whole blocks of {self.kind}"
        size = blocks * block_size
        for length in self.shape[1:]:
            size *= length
        return size


def text(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def _typed(value: Value) -> tuple[int, bytes]:
    """(type, bytes) of a value as the file has it. Whole numbers are unsigned alone and signed in a list."""
    match value:
        case bool():
            return BOOL, struct.pack("<B", value)
        case int():
            return UINT32, struct.pack("<I", value)
        case float():
            return FLOAT32, struct.pack("<f", value)
        case str():
            return STRING, text(value)
    first = value[0]
    kinds = {bool: (BOOL, "B"), int: (INT32, "i"), float: (FLOAT32, "f"), str: (STRING, "")}
    kind, letter = kinds[type(first)]
    items = b"".join(map(text, value)) if kind == STRING else struct.pack(f"<{len(value)}{letter}", *value)  # type: ignore[arg-type]
    return ARRAY, struct.pack("<IQ", kind, len(value)) + items


def entry(key: str, value: Value) -> bytes:
    kind, raw = _typed(value)
    return text(key) + struct.pack("<I", kind) + raw


def padded(size: int) -> int:
    return -(-size // ALIGNMENT) * ALIGNMENT


def head(values: Mapping[str, Value], weights: Iterable[Weights]) -> bytes:
    """Everything before the weights: the values, and what lies where."""
    index, offset = [], 0
    for table in weights:
        number = WEIGHT_TYPES[table.kind][0]
        shape = struct.pack(f"<I{len(table.shape)}Q", len(table.shape), *table.shape)
        index.append(text(table.name) + shape + struct.pack("<IQ", number, offset))
        offset += padded(table.size)
    counts = struct.pack("<IQQ", VERSION, len(index), len(values))
    whole = b"GGUF" + counts + b"".join(entry(*item) for item in values.items()) + b"".join(index)
    return whole.ljust(padded(len(whole)), b"\0")


def model_bytes(values: Mapping[str, Value], weights: Sequence[Weights]) -> bytes:
    """The whole file, for a small model."""
    tables = ((table.data or b"").ljust(padded(table.size), b"\0") for table in weights)
    return head(values, weights) + b"".join(tables)


class UnwrittenModel(io.BytesIO):
    """A model of any size without a disk: its head, and after it weights of which only the size is known."""

    def __init__(self, values: Mapping[str, Value], weights: Sequence[Weights]) -> None:
        super().__init__(head(values, weights))
        self.size = len(self.getbuffer()) + sum(padded(table.size) for table in weights)

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        return self.size if whence == os.SEEK_END else super().seek(offset, whence)


def write_empty_model(path: Path, values: Mapping[str, Value], weights: Sequence[Weights]) -> None:
    """A file with the build of a large model and nothing but zeros in it. On Linux they take no room on the disk, on
    Windows all of it: to read only the head, an ``UnwrittenModel`` is enough."""
    with path.open("wb") as file:
        file.write(head(values, weights))
        file.truncate(file.tell() + sum(padded(table.size) for table in weights))

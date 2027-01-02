"""Reads the head of a model file (GGUF) without trusting it.

A model file comes from strangers, and the engine that loads it is written in C++, where a wrong length can become a way
in. So this reader goes first. Every length is compared with what is left of the file before anything is read, only what
is needed is kept, and the work ends soon however the file is made. What passes here is built as the format says; the
engine (ggml/src/gguf.cpp) refuses nothing of it for its form. Whether the weights make sense, nobody can tell from it.

The format: https://github.com/ggml-org/ggml/blob/master/docs/gguf.md
"""

from __future__ import annotations

import math
import os
import re
import struct
from collections.abc import Mapping
from dataclasses import dataclass
from typing import BinaryIO

# More than any real model has, and little enough to be read in seconds with a few megabytes of memory. The largest
# heads of today have 15 MB, nearly all of it the dictionary.
MAX_HEAD = 64 * 1024**2
MAX_VALUES = 1024
MAX_TABLES = 65_536
MAX_LIST = 4 * 1024**2
MAX_KEY = 1024
MAX_TABLE_NAME = 63  # the engine keeps no more of it
MAX_DIMENSIONS = 4
MAX_LAYERS = 512  # the engine has no room for more
# Of longer texts and lists only the length is kept: nobody here needs the dictionary itself, or the licence. What is
# needed are lists with one entry for each layer.
MAX_KEPT_TEXT = 1024
MAX_KEPT_LIST = MAX_LAYERS
MAX_TITLE = 80

# So much of a dictionary is read at a time: as if every entry had 32 bytes, which is a little more than they have.
_LOOK_AHEAD, _ENTRY = 1024**2, 32

VERSIONS = (2, 3)
ALIGNMENT, SMALLEST_ALIGNMENT, USUAL_ALIGNMENT = "general.alignment", 8, 32
ARCHITECTURE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
_LAYER = re.compile(r"blk\.(\d+)\.")  # how the tables of a layer begin

BELONGS_TO_A_MODEL = "This file belongs to a model but is not one."

_UINT32, _UINT64 = struct.Struct("<I"), struct.Struct("<Q")
# The types of values, as the format numbers them.
_UINT32_KIND, _BOOL, _TEXT, _LIST = 4, 7, 8, 9
_NUMBERS = {
    0: struct.Struct("<B"),
    1: struct.Struct("<b"),
    2: struct.Struct("<H"),
    3: struct.Struct("<h"),
    _UINT32_KIND: _UINT32,
    5: struct.Struct("<i"),
    6: struct.Struct("<f"),
    _BOOL: struct.Struct("<B"),
    10: _UINT64,
    11: struct.Struct("<q"),
    12: struct.Struct("<d"),
}
# How weights are packed: number in the file -> (name, weights in one block, bytes of a block). The engine's own list is
# GGML_QUANT_SIZES in gguf-py/gguf/constants.py; the integration test compares the two.
TABLE_KINDS = {
    0: ("F32", 1, 4),
    1: ("F16", 1, 2),
    2: ("Q4_0", 32, 18),
    3: ("Q4_1", 32, 20),
    6: ("Q5_0", 32, 22),
    7: ("Q5_1", 32, 24),
    8: ("Q8_0", 32, 34),
    9: ("Q8_1", 32, 36),
    10: ("Q2_K", 256, 84),
    11: ("Q3_K", 256, 110),
    12: ("Q4_K", 256, 144),
    13: ("Q5_K", 256, 176),
    14: ("Q6_K", 256, 210),
    15: ("Q8_K", 256, 292),
    16: ("IQ2_XXS", 256, 66),
    17: ("IQ2_XS", 256, 74),
    18: ("IQ3_XXS", 256, 98),
    19: ("IQ1_S", 256, 50),
    20: ("IQ4_NL", 32, 18),
    21: ("IQ3_S", 256, 110),
    22: ("IQ2_S", 256, 82),
    23: ("IQ4_XS", 256, 136),
    24: ("I8", 1, 1),
    25: ("I16", 1, 2),
    26: ("I32", 1, 4),
    27: ("I64", 1, 8),
    28: ("F64", 1, 8),
    29: ("IQ1_M", 256, 56),
    30: ("BF16", 1, 2),
    34: ("TQ1_0", 256, 54),
    35: ("TQ2_0", 256, 66),
    39: ("MXFP4", 32, 17),
    40: ("NVFP4", 64, 36),
    41: ("Q1_0", 128, 18),
    42: ("Q2_0", 64, 18),
    43: ("F8_E4M3", 1, 1),
    143: ("PTQ1_0", 128, 28),
}


class ModelFileError(Exception):
    """Why a file is refused: ``reason`` is a stable name for it, the message says it in words for a person."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def _damaged(what: str) -> ModelFileError:
    return ModelFileError("damaged", f"The model file is damaged: {what}.")


@dataclass(frozen=True, slots=True)
class Omitted:
    """Stands for a long text or list, of which only the length was kept."""

    length: int


type Value = bool | int | float | str | tuple[bool, ...] | tuple[int, ...] | tuple[float, ...] | Omitted


@dataclass(frozen=True, slots=True)
class Table:
    """One table of weights. The first number of its shape is the length of a row."""

    name: str
    shape: tuple[int, ...]
    kind: str
    size: int  # in bytes


@dataclass(frozen=True, slots=True)
class ModelHead:
    """What a model file says about itself."""

    values: Mapping[str, Value]
    tables: tuple[Table, ...]

    @property
    def architecture(self) -> str:
        """The kind of model. Most other values have it at the front of their name."""
        return str(self.values["general.architecture"])

    @property
    def title(self) -> str:
        """What the model calls itself, in one line that can be shown to a person; empty when it says nothing."""
        said = self.values.get("general.name")
        shown = "".join(letter if letter.isprintable() else " " for letter in said) if isinstance(said, str) else ""
        return " ".join(shown.split())[:MAX_TITLE].strip()

    def number(self, name: str, default: int | None = None, least: int = 0, most: int | None = None) -> int:
        """A whole number about this kind of model, for example "block_count"; the default where the file has none."""
        value = self.values.get(f"{self.architecture}.{name}", default)
        if value is None:
            raise ModelFileError("other-kind", f"This is not a model one can talk to: it does not say its {name}.")
        if isinstance(value, bool) or not isinstance(value, int) or value < least:
            raise _damaged(f"its {name} is not a number that could be right")
        if most is not None and value > most:
            raise _damaged(f"its {name} is larger than that of any model")
        return value

    def numbers(self, name: str, length: int, default: int) -> tuple[int, ...]:
        """One whole number for each layer. A file with the same number for all of them has it only once."""
        value = self.values.get(f"{self.architecture}.{name}")
        if not isinstance(value, tuple | Omitted):
            return (self.number(name, default),) * length
        if isinstance(value, Omitted) or len(value) < length:
            raise _damaged(f"its {name} does not have one entry for each layer")
        if any(isinstance(entry, float) or entry < 0 for entry in value):
            raise _damaged(f"its {name} has an entry that cannot be right")
        return tuple(int(entry) for entry in value[:length])

    def length(self, key: str) -> int:
        """How many entries a list has; 0 where the file has none. The key is the whole one."""
        value = self.values.get(key)
        if isinstance(value, Omitted):
            return value.length
        return len(value) if isinstance(value, tuple) else 0


class _Source:
    """A file from its start on, of which nobody gets more than there is."""

    def __init__(self, file: BinaryIO) -> None:
        self._file = file
        self.size = file.seek(0, os.SEEK_END)
        self.position = file.seek(0)

    def _advance(self, size: int) -> None:
        if size > self.size - self.position:
            raise ModelFileError("cut-off", "The model file is not complete: it ends too early.")
        if size > MAX_HEAD - self.position:
            raise _damaged("its description is longer than that of any model")
        self.position += size

    def take(self, size: int) -> bytes:
        self._advance(size)
        data = self._file.read(size)
        if len(data) != size:  # it was cut while it was being read
            raise ModelFileError("cut-off", "The model file is not complete: it ends too early.")
        return data

    def skip(self, size: int) -> None:
        self._advance(size)
        self._file.seek(size, os.SEEK_CUR)

    def number(self, form: struct.Struct = _UINT32) -> int:
        (value,) = form.unpack(self.take(form.size))
        return value

    def skip_texts(self, count: int) -> None:
        """Pass over so many texts, each with its length in front. A dictionary has half a million of them, so they are
        not read one by one."""
        most = min(_LOOK_AHEAD, count * _ENTRY)  # a short list must not cost more than its own size
        ahead, at = b"", 0
        for _ in range(count):
            if len(ahead) - at < _UINT64.size:
                self.skip(at)
                ahead, at = self._file.read(most), 0
                self._file.seek(-len(ahead), os.SEEK_CUR)
                if len(ahead) < _UINT64.size:  # the file ends here: say so as always
                    self.take(_UINT64.size)
            (size,) = _UINT64.unpack_from(ahead, at)
            at += _UINT64.size + size
        self.skip(at)

    def text(self, size: int) -> str:
        """Some programs write the path of a file into it as their computer does. That is no reason to refuse it."""
        return self.take(size).decode("utf-8", errors="replace")

    def name(self, longest: int) -> str:
        size = self.number(_UINT64)
        if not 1 <= size <= longest:
            raise _damaged("a name in it is empty or too long")
        name = self.text(size)
        if not name.isprintable() or "\N{REPLACEMENT CHARACTER}" in name:
            raise _damaged("a name in it has characters that do not belong there")
        return name


def _truth(number: int) -> bool:
    if number not in (0, 1):
        raise _damaged("a yes or no in it is neither")
    return number == 1


def _read_value(source: _Source, kind: int) -> Value:
    if kind == _LIST:
        return _read_list(source)
    if kind == _TEXT:
        size = source.number(_UINT64)
        if size <= MAX_KEPT_TEXT:
            return source.text(size)
        source.skip(size)
        return Omitted(size)
    if kind not in _NUMBERS:
        raise _damaged("a value in it has an unknown type")
    number = source.number(_NUMBERS[kind])
    return _truth(number) if kind == _BOOL else number


def _read_list(source: _Source) -> Value:
    kind, length = source.number(), source.number(_UINT64)
    if length > MAX_LIST:
        raise _damaged("a list in it is longer than that of any model")
    if kind == _TEXT:
        source.skip_texts(length)
        return Omitted(length)
    if kind not in _NUMBERS:
        raise _damaged("a list in it has entries of an unknown type")
    form = _NUMBERS[kind]
    if length > MAX_KEPT_LIST:
        source.skip(length * form.size)
        return Omitted(length)
    numbers = tuple(number for (number,) in form.iter_unpack(source.take(length * form.size)))
    return tuple(map(_truth, numbers)) if kind == _BOOL else numbers


def _read_values(source: _Source, count: int) -> dict[str, Value]:
    values: dict[str, Value] = {}
    for _ in range(count):
        key, kind = source.name(MAX_KEY), source.number()
        if key in values:
            raise _damaged("it says the same thing twice")
        if key == ALIGNMENT and kind != _UINT32_KIND:
            raise _damaged("its tables start at impossible places")
        values[key] = _read_value(source, kind)
    return values


def _alignment(values: Mapping[str, Value]) -> int:
    alignment = values.get(ALIGNMENT, USUAL_ALIGNMENT)
    if not isinstance(alignment, int) or alignment < SMALLEST_ALIGNMENT or alignment.bit_count() != 1:
        raise _damaged("its tables start at impossible places")
    return alignment


def _read_tables(source: _Source, count: int, alignment: int) -> tuple[Table, ...]:
    def aligned(position: int) -> int:
        return -(-position // alignment) * alignment

    tables: dict[str, Table] = {}
    start = end = 0  # of the table, counted from where the weights begin
    for _ in range(count):
        name = source.name(MAX_TABLE_NAME)
        dimensions = source.number()
        if name in tables or dimensions > MAX_DIMENSIONS:
            raise _damaged("one of its tables is there twice or has an impossible shape")
        shape = tuple(source.number(_UINT64) for _ in range(dimensions)) or (1,)  # without any it is a single number
        number = source.number()
        if number not in TABLE_KINDS:
            raise ModelFileError("other-version", "This model is packed in a way that this system does not know yet.")
        kind, per_block, block_size = TABLE_KINDS[number]
        if 0 in shape or shape[0] % per_block:
            raise _damaged("one of its tables has an impossible shape")
        if source.number(_UINT64) != aligned(end):
            raise _damaged("its tables do not follow one another")
        start = aligned(end)
        tables[name] = Table(name, shape, kind, math.prod(shape) // per_block * block_size)
        end = start + tables[name].size
    if aligned(source.position) + end > source.size:
        raise ModelFileError("cut-off", "The model file is not complete: weights are missing at its end.")
    return tuple(tables.values())


def _only_makes_another_faster(head: ModelHead) -> bool:
    """Whether this is a helper that guesses the next words for a larger model. Publishers put it beside that model. It
    says that it is a model, but nobody can talk to it, and the engine does not load it alone.

    Either it names the layers of the model it is for (the engine asks only helpers for that), or it has no other layers
    than those that guess: many models have some at their end, and they are also published without the rest.
    """
    kind = head.architecture
    if f"{kind}.target_layers" in head.values:
        return True
    layers, guessing = (head.values.get(f"{kind}.{name}") for name in ("block_count", "nextn_predict_layers"))
    if not isinstance(layers, int) or not isinstance(guessing, int) or guessing < 1:
        return False
    there = [int(found[1]) for table in head.tables if (found := _LAYER.match(table.name))]
    return all(layer >= layers - guessing for layer in there)


def read_head(file: BinaryIO) -> ModelHead:
    """The head of the model in ``file``, from its start. Raises ``ModelFileError`` when anything about it is wrong."""
    source = _Source(file)
    if source.size < 4 or source.take(4) != b"GGUF":
        raise ModelFileError("not-a-model", "This is not a model file (GGUF).")
    if source.number() not in VERSIONS:
        raise ModelFileError("other-version", "This model file has a version that this system cannot read.")
    tables, values = source.number(_UINT64), source.number(_UINT64)
    if tables > MAX_TABLES or values > MAX_VALUES:
        raise _damaged("it says it has more parts than any model")
    known = _read_values(source, values)
    architecture = known.get("general.architecture")
    if not isinstance(architecture, str) or not ARCHITECTURE.fullmatch(architecture):
        raise _damaged("it does not say what kind of model it is")
    parts = known.get("split.count", 1)
    if parts not in (0, 1):
        raise ModelFileError("one-part", "This is one of several parts of a model. The model is needed as one file.")
    if known.get("general.type", "model") != "model" or not tables:
        raise ModelFileError("other-kind", BELONGS_TO_A_MODEL)
    head = ModelHead(known, _read_tables(source, tables, _alignment(known)))
    if _only_makes_another_faster(head):
        raise ModelFileError("other-kind", BELONGS_TO_A_MODEL)
    return head

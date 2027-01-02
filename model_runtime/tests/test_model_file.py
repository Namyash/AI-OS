"""The reader for model files. Whatever a stranger writes into a file, the answer is a head or a refusal, and soon."""

from __future__ import annotations

import io
import random
import struct
import time
from collections.abc import Callable, Mapping

import pytest

from model_runtime.manager import model_file
from model_runtime.manager.model_file import ModelFileError, ModelHead, Omitted, Table, read_head
from model_runtime.tests import model_writer
from model_runtime.tests.model_writer import Value, Weights, entry, head, model_bytes, text
from model_runtime.tests.toy_model import toy_model

VALUES: dict[str, Value] = {"general.architecture": "llama", "llama.block_count": 2}
TABLE = Weights("token_embd.weight", (32, 4))


def model(values: Mapping[str, Value] = VALUES, *weights: Weights) -> bytes:
    return model_bytes(values, weights or (TABLE,))


def with_entry(raw: bytes) -> bytes:
    """A model whose head has this entry at the end of its values, as somebody wrote it by hand."""
    start = b"GGUF" + struct.pack("<IQQ", 3, 1, len(VALUES) + 1)
    values = b"".join(entry(*item) for item in VALUES.items()) + raw
    index = text(TABLE.name) + struct.pack("<I2QIQ", 2, *TABLE.shape, 0, 0)
    whole = start + values + index
    return whole.ljust(model_writer.padded(len(whole)), b"\0") + bytes(TABLE.size)


def typed(key: str, kind: int, raw: bytes) -> bytes:
    return text(key) + struct.pack("<I", kind) + raw


@pytest.mark.parametrize("size", [0, 5, 24, 90, 5000])
def test_what_comes_after_a_dictionary_is_found_however_long_its_words_are(size: int) -> None:
    """The words are not read one by one, so the reader has to count well."""
    chance = random.Random(size)  # noqa: S311
    words = [chance.randbytes(chance.randrange(2 * size + 1)) for _ in range(3000)]
    raw = struct.pack("<IQ", 8, len(words)) + b"".join(struct.pack("<Q", len(word)) + word for word in words)
    whole = bytearray(with_entry(typed("words", 9, raw) + typed("after", 4, struct.pack("<I", 7))))
    struct.pack_into("<Q", whole, 16, len(VALUES) + 2)
    values = read_head(io.BytesIO(whole)).values
    assert (values["words"], values["after"]) == (Omitted(3000), 7)


def test_short_lists_of_texts_do_not_make_the_reader_read_the_file_again_and_again() -> None:
    """A disc drive is slow. A head of a few kilobytes must not cost a gigabyte of reading."""

    class Counted(io.BytesIO):
        bytes_read = 0

        def read(self, size: int | None = -1) -> bytes:
            data = super().read(size)
            self.bytes_read += len(data)
            return data

    number = 900
    lists = b"".join(typed(f"x{one}", 9, struct.pack("<IQ", 8, 1) + text("a")) for one in range(number))
    raw = bytearray(with_entry(lists) + bytes(4 * 1024**2))
    struct.pack_into("<Q", raw, 16, len(VALUES) + number)
    file = Counted(raw)
    assert read_head(file).values["x7"] == Omitted(1)
    assert file.bytes_read < 5 * len(with_entry(lists))


def with_table(
    name: str = "a", shape: tuple[int, ...] = (32,), kind: int = 0, offset: int = 0, size: int = 128
) -> bytes:
    index = text(name) + struct.pack(f"<I{len(shape)}QIQ", len(shape), *shape, kind, offset)
    whole = b"GGUF" + struct.pack("<IQQ", 3, 1, 1) + entry("general.architecture", "llama") + index
    return whole.ljust(model_writer.padded(len(whole)), b"\0") + bytes(size)


def read(raw: bytes) -> ModelHead:
    return read_head(io.BytesIO(raw))


def refusal(raw: bytes) -> str:
    with pytest.raises(ModelFileError) as caught:
        read(raw)
    assert str(caught.value).endswith("."), "a sentence that can be shown to a person"
    return caught.value.reason


# ---------------------------------------------------------------------------------------------- what it understands
def test_it_reads_the_toy_model() -> None:
    found = read(toy_model())
    assert found.architecture == "llama"
    assert (found.number("block_count"), found.number("context_length")) == (1, 512)
    assert found.length("tokenizer.ggml.tokens") == 266
    assert found.tables[0] == Table("token_embd.weight", (288, 266), "F32", 288 * 266 * 4)
    assert len(found.tables) == 12


def test_every_type_of_value_is_understood() -> None:
    numbers = {
        0: ("B", 200),
        1: ("b", -5),
        2: ("H", 60_000),
        3: ("h", -300),
        4: ("I", 4_000_000_000),
        5: ("i", -70_000),
    }
    numbers |= {6: ("f", 0.5), 10: ("Q", 2**63), 11: ("q", -(2**62)), 12: ("d", 0.1)}
    for kind, (letter, number) in numbers.items():
        assert read(with_entry(typed("x", kind, struct.pack(f"<{letter}", number)))).values["x"] == number
        items = struct.pack(f"<IQ3{letter}", kind, 3, number, number, number)
        assert read(with_entry(typed("x", 9, items))).values["x"] == (number,) * 3
    values = read(
        model(VALUES | {"yes": True, "no": False, "text": "Grüße", "flags": [True, False], "none": ""})
    ).values
    assert [values[key] for key in ("yes", "no", "text", "flags", "none")] == [True, False, "Grüße", (True, False), ""]


def test_of_long_texts_and_lists_only_the_length_is_kept() -> None:
    long = model_file.MAX_KEPT_LIST + 1
    values = read(
        model(VALUES | {"text": "x" * 70_000, "list": [1] * long, "words": ["a", "bc"], "short": [1, 2]})
    ).values
    assert values["text"] == Omitted(70_000)
    assert values["list"] == Omitted(long)
    assert values["words"] == Omitted(2)
    assert values["short"] == (1, 2)


@pytest.mark.parametrize("version", model_file.VERSIONS)
def test_both_versions_that_the_engine_reads_are_read(version: int) -> None:
    raw = model()
    assert read(raw[:4] + struct.pack("<I", version) + raw[8:]).architecture == "llama"


@pytest.mark.parametrize("name", model_writer.WEIGHT_TYPES)
def test_the_size_of_a_table_follows_from_how_it_is_packed(name: str) -> None:
    (table,) = read(model(VALUES, Weights("a", (256, 3, 2), name))).tables
    _, per_block, block_size = model_writer.WEIGHT_TYPES[name]
    assert table == Table("a", (256, 3, 2), name, 6 * 256 // per_block * block_size)


def test_the_filling_after_the_last_table_may_be_missing_but_not_one_byte_of_the_table() -> None:
    raw = model(VALUES, Weights("a", (3,)))
    filling = model_writer.padded(12) - 12
    assert read(raw[:-filling]).tables[0].size == 12
    assert refusal(raw[: -filling - 1]) == "cut-off"


def test_what_the_engine_takes_as_well_is_no_reason_to_refuse_a_file() -> None:
    path = "C:\\Modèles".encode("cp1252")  # as an old program on Windows writes it: not in the way the format says
    found = read(with_entry(typed("quantize.imatrix.file", 8, struct.pack("<Q", len(path)) + path)))
    assert found.values["quantize.imatrix.file"] == "C:\\Mod\N{REPLACEMENT CHARACTER}les"
    assert read(with_table(shape=(), size=4)).tables == (Table("a", (1,), "F32", 4),), "a single number"


def test_another_alignment_is_followed() -> None:
    values = VALUES | {"general.alignment": 64}
    raw = head(values, (TABLE,))
    raw = raw.ljust(-(-len(raw) // 64) * 64, b"\0") + bytes(TABLE.size)
    assert len(read(raw).tables) == 1
    assert refusal(raw[:-1]) == "cut-off"


# ---------------------------------------------------------------------------------------------- what it refuses
@pytest.mark.parametrize("raw", [b"", b"GGU", b"PK\3\4" + bytes(100), bytes(range(256)) * 20])
def test_something_else_is_not_a_model_file(raw: bytes) -> None:
    assert refusal(raw) == "not-a-model"


@pytest.mark.parametrize("version", [0, 1, 4, 3 << 24])  # the last one: written by a computer that counts the other way
def test_a_version_the_engine_does_not_read_is_refused(version: int) -> None:
    assert refusal(b"GGUF" + struct.pack("<I", version) + model()[8:]) == "other-version"


def test_a_file_that_was_cut_anywhere_is_refused() -> None:
    whole = model(VALUES | {"list": [1, 2, 3], "words": ["a", "b"], "text": "hello"}, TABLE, Weights("b", (8,)))
    for length in range(4, len(whole)):
        assert refusal(whole[:length]) == "cut-off", length


def test_random_damage_never_leads_to_anything_but_a_head_or_a_refusal() -> None:
    chance = random.Random(20261225)  # noqa: S311 - the same damage in every run
    whole = model(VALUES | {"list": [1, 2, 3], "words": ["a", "b"], "text": "hello", "yes": True}, TABLE)
    whole = whole[: -TABLE.size] + bytes(TABLE.size)
    refused = 0
    for _ in range(4000):
        raw = bytearray(whole)
        for _ in range(chance.choice((1, 1, 2, 5))):
            raw[chance.randrange(len(raw) - TABLE.size)] = chance.choice(
                (0, 1, 0x7F, 0x80, 0xFF, chance.randrange(256))
            )
        try:
            read(bytes(raw))
        except ModelFileError:
            refused += 1
    assert refused > 2000, "most of this damage is noticed"


HUGE = 2**64 - 1
DAMAGED: dict[str, bytes] = {
    "more tables than there can be": model()[:8] + struct.pack("<Q", HUGE) + model()[16:],
    "more values than there can be": model()[:16] + struct.pack("<Q", HUGE) + model()[24:],
    "the same value twice": with_entry(entry("llama.block_count", 2)),
    "a value without a name": with_entry(typed("", 0, b"\0")),
    "a name that is too long": with_entry(typed("x" * 1025, 0, b"\0")),
    "a name with a character that cannot be seen": with_entry(typed("a\0b", 0, b"\0")),
    "a name that is no text": with_entry(struct.pack("<Q", 2) + b"\xff\xfe" + struct.pack("<I", 0) + b"\0"),
    "a value of an unknown type": with_entry(typed("x", 13, b"\0" * 8)),
    "a yes or no that is neither": with_entry(typed("x", 7, b"\2")),
    "a yes or no in a list that is neither": with_entry(typed("x", 9, struct.pack("<IQ", 7, 2) + b"\0\2")),
    "a list of lists": with_entry(typed("x", 9, struct.pack("<IQ", 9, 1) + struct.pack("<IQ", 0, 1) + b"\0")),
    "a list of an unknown type": with_entry(typed("x", 9, struct.pack("<IQ", 99, 1) + b"\0")),
    "a list that is longer than any": with_entry(typed("x", 9, struct.pack("<IQ", 0, HUGE))),
    "a list of texts that is longer than any": with_entry(typed("x", 9, struct.pack("<IQ", 8, HUGE))),
    "no kind of model": model({"llama.block_count": 2}),
    "a kind of model that is a number": model({"general.architecture": 7}),
    "a kind of model that is a path": model({"general.architecture": "../llama"}),
    "a kind of model that ends in a path": model({"general.architecture": "llama/../.."}),
    "an alignment of nothing": model(VALUES | {"general.alignment": 0}),
    "an alignment that is too small": model(VALUES | {"general.alignment": 4}),
    "an alignment that is no power of two": model(VALUES | {"general.alignment": 48}),
    "an alignment that is a text": model(VALUES | {"general.alignment": "32"}),
    "an alignment written in a way the engine does not read": with_entry(
        typed("general.alignment", 10, b"\x20" + bytes(7))
    ),
    "a table with five dimensions": with_table(shape=(32, 1, 1, 1, 1)),
    "a table without content": with_table(shape=(32, 0)),
    "a row that does not fill its blocks": with_table(shape=(33,), kind=8),
    "a table that does not start at the beginning": with_table(offset=32, size=512),
    "a table without a name": with_table(name=""),
    "a table with a name the engine would cut": with_table(name="x" * 64),
    "two tables with one name": model(VALUES, TABLE, TABLE),
}


@pytest.mark.parametrize("what", DAMAGED)
def test_what_no_program_writes_is_refused(what: str) -> None:
    assert refusal(DAMAGED[what]) == "damaged"


def test_the_changes_above_are_the_reason_for_the_refusals() -> None:
    assert read(with_entry(entry("x", 1))).values["x"] == 1
    assert read(with_table()).tables == (Table("a", (32,), "F32", 128),)


CUT_OFF: dict[str, bytes] = {
    "a text longer than the file": with_entry(typed("x", 8, struct.pack("<Q", HUGE))),
    "a list longer than the file": with_entry(typed("x", 9, struct.pack("<IQ", 12, model_file.MAX_LIST))),
    "a table larger than any disk": with_table(shape=(HUGE, HUGE, HUGE, HUGE)),
}


@pytest.mark.parametrize("what", CUT_OFF)
def test_what_is_longer_than_the_file_is_not_even_begun(what: str) -> None:
    began = time.monotonic()
    assert refusal(CUT_OFF[what]) == "cut-off"
    assert time.monotonic() - began < 1


def test_the_file_is_never_asked_for_more_than_is_left_of_it() -> None:
    asked: list[tuple[int, int]] = []

    class Watched(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            asked.append((self.tell(), size or 0))
            return super().read(size)

    # A list of 96 bytes. That would fit into the file, but not after what comes before it.
    a_list = struct.pack("<IQ", 12, 12)
    whole = with_entry(typed("x", 9, a_list + bytes(96)))
    size = whole.index(a_list) + len(a_list) + 8
    assert size > 96
    with pytest.raises(ModelFileError):
        read_head(Watched(whole[:size]))
    assert asked and all(0 < length <= size - position for position, length in asked)


@pytest.mark.parametrize("limit", ["MAX_VALUES", "MAX_TABLES"])
def test_the_number_of_parts_is_limited_even_when_they_are_all_there(
    limit: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = model(VALUES, TABLE, Weights("b", (8,)))
    monkeypatch.setattr(model_file, limit, 2)
    assert len(read(raw).tables) == len(read(raw).values) == 2
    monkeypatch.setattr(model_file, limit, 1)
    assert refusal(raw) == "damaged"


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (with_table(kind=99), "other-version"),
        (model(VALUES | {"split.count": 3}), "one-part"),
        (model(VALUES | {"general.type": "adapter"}), "other-kind"),
        (model_bytes(VALUES, ()), "other-kind"),
    ],
    ids=["packed in an unknown way", "one part of several", "an addition to a model", "no weights at all"],
)
def test_a_sound_file_that_is_of_no_use_is_refused_with_its_own_reason(raw: bytes, reason: str) -> None:
    assert refusal(raw) == reason


def with_layers(says: Mapping[str, Value], *layers: int) -> bytes:
    """A file that says this about itself, with a table for each of these layers beside those that every model has."""
    tables = [Weights(f"blk.{layer}.attn_norm.weight", (32,)) for layer in layers]
    return model(VALUES | says, TABLE, *tables, Weights("output_norm.weight", (32,)))


# Publishers put such a file beside a large model, which writes faster with it. It is much smaller than the model, says
# that it is a model, and cannot be used alone.
HELPERS: dict[str, bytes] = {
    "all its layers only guess": with_layers({"llama.block_count": 4, "llama.nextn_predict_layers": 4}, 0, 1, 2, 3),
    "the guessing layer of a model, without the others": with_layers(
        {"llama.block_count": 33, "llama.nextn_predict_layers": 1}, 32
    ),
    "several of them": with_layers({"llama.block_count": 34, "llama.nextn_predict_layers": 2}, 32, 33),
    "it names the layers of the model it is for": with_layers({"llama.target_layers": [2, 14, 25]}, 0, 1),
}


@pytest.mark.parametrize("what", HELPERS)
def test_a_helper_that_only_makes_another_model_faster_is_no_model(what: str) -> None:
    with pytest.raises(ModelFileError) as caught:
        read(HELPERS[what])
    assert (caught.value.reason, str(caught.value)) == ("other-kind", model_file.BELONGS_TO_A_MODEL)


@pytest.mark.parametrize(
    "says",
    [
        {},
        {"llama.nextn_predict_layers": 0},
        {"llama.nextn_predict_layers": 1},
        {"llama.block_count": 3, "llama.nextn_predict_layers": 1},
        {"llama.nextn_predict_layers": "one"},
        {"llama.block_count": "three", "llama.nextn_predict_layers": 1},
        {"other.nextn_predict_layers": 2, "other.target_layers": [1]},
    ],
    ids=str,
)
def test_a_model_that_has_all_its_layers_is_one_also_with_guessing_layers_of_its_own(says: dict[str, Value]) -> None:
    assert read(with_layers(says, 0, 1, 2)).architecture == "llama"


def test_a_model_without_guessing_layers_may_call_its_layers_what_it_likes() -> None:
    assert read(with_layers({"llama.nextn_predict_layers": 0})).architecture == "llama"


def test_a_model_that_says_it_has_one_part_is_a_whole_one() -> None:
    assert read(model(VALUES | {"split.count": 1, "general.type": "model"})).architecture == "llama"


def test_the_work_ends_however_the_file_is_made(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model_file, "MAX_HEAD", 100_000)
    endless = with_entry(typed("x", 9, struct.pack("<IQ", 8, 50_000) + struct.pack("<Q", 0) * 50_000))
    assert refusal(endless) == "damaged"


def test_a_file_that_shrinks_while_it_is_read_is_refused() -> None:
    class Shrinking(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            return super().read(size)[:-1] if self.tell() > 40 else super().read(size)

    with pytest.raises(ModelFileError) as caught:
        read_head(Shrinking(model()))
    assert caught.value.reason == "cut-off"


# ---------------------------------------------------------------------------------------------- asking the head
def test_numbers_are_asked_for_by_their_name_without_the_kind() -> None:
    found = read(model(VALUES | {"llama.big": 2_000_000_000}))
    assert found.number("block_count") == 2
    assert found.number("missing", 7) == 7
    assert found.numbers("block_count", 3, 0) == (2, 2, 2)
    assert found.numbers("missing", 2, 5) == (5, 5)


def test_one_number_for_each_layer_is_given_as_it_is() -> None:
    found = read(model(VALUES | {"llama.heads": [8, 0, 8, 4], "llama.flags": [True, False]}))
    assert found.numbers("heads", 4, 0) == (8, 0, 8, 4)
    assert found.numbers("heads", 2, 0) == (8, 0), "a file may have more: layers that the engine does not use"
    assert found.numbers("flags", 2, 0) == (1, 0)
    assert (found.length("llama.heads"), found.length("missing")) == (4, 0)


SENSELESS: dict[str, tuple[Value, Callable[[ModelHead], object]]] = {
    "a text for a number": ("two", lambda found: found.number("x")),
    "a yes for a number": (True, lambda found: found.number("x")),
    "a fraction for a number": (1.5, lambda found: found.number("x")),
    "a number no model has": (2_000_000_000, lambda found: found.number("x", most=1024)),
    "too few entries": ([1, 2], lambda found: found.numbers("x", 3, 0)),
    "an entry below nothing": ([1, -2], lambda found: found.numbers("x", 2, 0)),
    "entries that are fractions": ([1.0, 2.0], lambda found: found.numbers("x", 2, 0)),
    "more entries than any model has layers": ([1] * 2000, lambda found: found.numbers("x", 2, 0)),
}


@pytest.mark.parametrize("what", SENSELESS)
def test_a_number_that_cannot_be_right_is_refused(what: str) -> None:
    value, ask = SENSELESS[what]
    found = read(model(VALUES | {"llama.x": value}))
    with pytest.raises(ModelFileError) as caught:
        ask(found)
    assert caught.value.reason == "damaged"


def test_a_negative_number_is_refused_as_well() -> None:
    found = read(with_entry(typed("llama.x", 5, struct.pack("<i", -1))))
    with pytest.raises(ModelFileError):
        found.number("x")


def test_a_file_that_does_not_say_what_a_language_model_has_to_say_is_something_else() -> None:
    with pytest.raises(ModelFileError) as caught:
        read(model()).number("context_length")
    assert caught.value.reason == "other-kind"

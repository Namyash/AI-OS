"""The folder of the models: safe names, and nobody ever sees half a model."""

from __future__ import annotations

import os
import random
import re
import string
from pathlib import Path
from types import SimpleNamespace

import pytest

from model_runtime.manager.checksum_list import LIST, read_list
from model_runtime.store import folder as module
from model_runtime.store.folder import INCOMING, KEPT_FREE, MODEL_FILE, Folder, name_for

SUM, OTHER = "ab" * 32, "cd" * 32


@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("Llama-3.2-1B-Instruct-Q4_K_M.gguf", "Llama-3.2-1B-Instruct-Q4_K_M.gguf"),
        ("folder/deeper/small.GGUF", "small.gguf"),
        ("model001.ggu", "model001.gguf"),
        ("../../etc/passwd", "passwd.gguf"),
        ("x" * 100 + ".gguf", "x" * 100 + ".gguf"),
    ],
)
def test_a_good_name_stays_as_it_is(path: str, name: str) -> None:
    assert name_for(path) == name


@pytest.mark.parametrize(
    ("path", "begins"),
    [
        ("My model (copy) Größe.gguf", "My-model-copy-Gr-e"),
        ("-rf.gguf", "rf"),
        (".incoming", "incoming"),
        ("...", "model"),
        ("модель.gguf", "model"),
        ("a.gg.ggufuf.gguf", "a.gg-ggufuf"),
        ("x" * 101 + ".gguf", "x" * 91),
        # Under these names the engine would not show them.
        ("mmproj-model-f16.gguf", "model--model-f16"),
        ("gemma-mmproj.gguf", "gemma-model"),
        ("mtp-gemma.gguf", "model-gemma"),
        ("-mtp-gemma.gguf", "model-gemma"),
        ("eagle3-gemma.gguf", "model-gemma"),
        ("dspark ü.gguf", "model"),
    ],
)
def test_another_name_is_made_harmless_and_says_that_it_was_another_one(path: str, begins: str) -> None:
    name = name_for(path)
    assert re.fullmatch(re.escape(begins) + r"-[0-9a-f]{8}\.gguf", name) and name_for(path) == name


def test_two_names_never_become_the_same_even_when_no_letter_of_them_can_be_used() -> None:
    names = [
        "первая.gguf",
        "вторая.gguf",
        "模型.gguf",
        "模型 2.gguf",
        "a b.gguf",
        "a-b.gguf",
        "a  b.gguf",
        "y" * 200,
        "y" * 201,
    ]
    assert len({name_for(name) for name in names}) == len(names)


def test_whatever_a_file_is_called_its_name_here_follows_the_rules() -> None:
    chance = random.Random(3)  # noqa: S311 - the same names in every run
    pieces = [
        *string.printable,
        ".gguf",
        ".ggu",
        "mmproj",
        "mtp-",
        "dspark-",
        "dflash-",
        "eagle3-",
        "ü",
        "\u202e",
        "/",
        "a",
        "b",
    ]
    for _ in range(20_000):
        name = name_for("".join(chance.choices(pieces, k=chance.randrange(12))))
        stem = name.removesuffix(".gguf")
        assert MODEL_FILE.fullmatch(name) and ".gguf" not in stem and "mmproj" not in stem
        assert not stem.startswith(("mtp-", "dspark-", "dflash-", "eagle3-"))


def test_what_comes_in_has_no_name_of_a_model_until_it_is_accepted(tmp_path: Path) -> None:
    folder = Folder(tmp_path)
    with folder.receive() as file:
        file.write(b"half a model\n")
    assert [path.name for path in tmp_path.iterdir()] == [INCOMING]
    folder.accept("a.gguf", SUM)
    assert folder.has("a.gguf") and (tmp_path / "a.gguf").read_bytes() == b"half a model\n"
    folder.delete("a.gguf")
    assert [path.name for path in tmp_path.iterdir()] == [LIST]


def test_the_checksums_of_the_models_that_are_here_lie_beside_them(tmp_path: Path) -> None:
    folder = Folder(tmp_path)

    def listed() -> dict[str, str]:
        return dict(read_list((tmp_path / LIST).read_bytes()))

    for name, checksum in (("b.gguf", OTHER), ("a.gguf", SUM)):
        folder.receive().close()
        folder.accept(name, checksum)
    assert (tmp_path / LIST).read_text() == f"{SUM}  a.gguf\n{OTHER}  b.gguf\n"
    (tmp_path / "a.gguf").unlink()  # not by the store
    folder.delete("missing.gguf")  # that is as good as if it had been here
    assert listed() == {"b.gguf": OTHER}
    (tmp_path / LIST).write_bytes(b"\0 not a list \xff\n")
    folder.delete("b.gguf")
    assert listed() == {}
    with pytest.raises(ValueError, match="name of a model"):
        folder.delete("../b.gguf")


def test_what_was_left_behind_is_replaced_and_discarded(tmp_path: Path) -> None:
    folder = Folder(tmp_path)
    (tmp_path / INCOMING).write_bytes(b"from before the power failed")
    with folder.receive() as file:
        file.write(b"new")
    assert (tmp_path / INCOMING).read_bytes() == b"new"
    folder.discard()
    folder.discard()  # there is nothing left, and that is fine
    assert list(tmp_path.iterdir()) == []


def test_a_change_of_names_goes_to_the_disk_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    remembered = []
    monkeypatch.setattr(Folder, "_remember", lambda folder: remembered.append(folder.has("a.gguf")))
    folder = Folder(tmp_path)
    folder.receive().close()
    folder.accept("a.gguf", SUM)
    folder.delete("a.gguf")
    assert remembered == [True, False]


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_nobody_else_reads_it_before_it_is_accepted_and_then_only_the_group(tmp_path: Path) -> None:
    folder = Folder(tmp_path)
    folder.receive().close()
    assert (tmp_path / INCOMING).stat().st_mode & 0o777 == 0o600
    folder.accept("a.gguf", SUM)
    assert {path.name: path.stat().st_mode & 0o777 for path in tmp_path.iterdir()} == {"a.gguf": 0o640, LIST: 0o640}


@pytest.mark.parametrize("name", ["../a.gguf", "a.txt", ".incoming", "", "a.gguf/", "sub/a.gguf", "missing.gguf"])
def test_only_a_file_with_the_name_of_a_model_is_one(tmp_path: Path, name: str) -> None:
    (tmp_path / "models").mkdir()
    for path in (tmp_path / "a.gguf", tmp_path / "models" / "a.txt", tmp_path / "models" / INCOMING):
        path.write_bytes(b"")
    assert not Folder(tmp_path / "models").has(name)


def test_a_folder_with_the_name_of_a_model_is_none(tmp_path: Path) -> None:
    (tmp_path / "a.gguf").mkdir()
    assert not Folder(tmp_path).has("a.gguf")


def test_some_of_the_disk_is_kept_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for free, room in ((KEPT_FREE + 500, 500), (KEPT_FREE, 0), (10, 0)):
        monkeypatch.setattr(module.shutil, "disk_usage", lambda _path, free=free: SimpleNamespace(free=free))
        assert Folder(tmp_path).room() == room

"""The disc for the image test does what it is made for: the store itself says so, without an image."""

from __future__ import annotations

from pathlib import Path

import pytest

from model_runtime.tests.store_support import Computer
from tests.end_to_end import models_disc
from tests.end_to_end.models_disc import write_models_disc

GIB = 1024**3


@pytest.fixture
def computer(tmp_path: Path) -> Computer:
    computer = Computer(tmp_path)
    write_models_disc(computer.dev / "sr0")
    return computer


def test_three_of_its_files_must_not_come_in_and_the_page_shows_them_in_this_order(
    computer: Computer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(computer.folder, "room", lambda: 12 * GIB)  # about what the test's disk has left
    (disc,) = computer.drives.show()
    assert [(model["path"], model["name"], model["reason"]) for model in disc["models"]] == [  # type: ignore[attr-defined]
        ("1-letter.gguf", "1-letter", "not-a-model"),
        ("2-huge.gguf", "Big model", "no-room"),
        ("3-damaged.gguf", "Bad model", None),  # only its checksum gives it away, when it has been copied
        ("4-toy.gguf", "Toy model", None),
    ]
    assert disc["models"][1]["size_bytes"] > 8 * 10**12  # type: ignore[index]


def test_the_disc_itself_is_small(computer: Computer) -> None:
    assert (computer.dev / "sr0").stat().st_size < 10 * 1024**2


def test_the_damaged_one_differs_from_what_the_disc_says_in_a_single_bit(computer: Computer) -> None:
    with computer.drives.open("sr0") as disc:
        found = {file.path: disc.open(file).read() for file in disc.files if not file.path.startswith("2-")}
    damaged, meant = found["3-damaged.gguf"], models_disc.FILES["3-damaged.gguf"]
    assert sum((one ^ other).bit_count() for one, other in zip(damaged, meant, strict=True)) == 1
    assert found["4-toy.gguf"] == models_disc.FILES["4-toy.gguf"]

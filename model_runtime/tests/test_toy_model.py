"""The toy model file. That the real engine loads it and gives its answer is checked by integration/run.sh."""

from __future__ import annotations

import runpy
import struct
import sys
from pathlib import Path

import pytest

from model_runtime.tests import toy_model


def test_it_is_a_model_file_of_the_current_format_and_small_enough_to_make_for_every_test() -> None:
    made = toy_model.toy_model()
    magic, version = struct.unpack_from("<4sI", made)
    assert (magic, version) == (b"GGUF", 3)
    assert len(made) < 3_000_000


def test_it_is_the_same_file_every_time_so_that_a_checksum_of_it_can_be_compared() -> None:
    assert toy_model.toy_model() == toy_model.toy_model()


def test_the_command_writes_the_file_it_is_told_to(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "toy.gguf"
    monkeypatch.setattr(sys, "argv", ["toy_model", str(target)])
    runpy.run_path(str(toy_model.__file__), run_name="__main__")
    assert target.read_bytes() == toy_model.toy_model()

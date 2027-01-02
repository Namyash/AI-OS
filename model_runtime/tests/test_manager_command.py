"""The command: python3 -m model_runtime.manager <model file>."""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

import pytest

from model_runtime.manager import __main__ as command
from model_runtime.manager.machine import Machine, MachineError
from model_runtime.tests.toy_model import GIVES_NUMBERS, toy_model

GIB = 1024**3


@pytest.fixture
def toy(tmp_path: Path) -> str:
    path = tmp_path / "toy.gguf"
    path.write_bytes(toy_model())
    return str(path)


@pytest.fixture(autouse=True)
def computer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(command, "read_machine", lambda: Machine(8 * GIB, 5 * GIB, 4, 3, ("VMware",)))


def test_it_says_whether_the_model_fits_and_what_the_computer_has(toy: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert command.main([toy]) == 0
    first, second = capsys.readouterr().out.splitlines()
    assert first.startswith("toy fits: it needs 0.1 GiB of memory, and 5.0 GiB are free.")
    assert second == "This computer: 8.0 GiB of memory, 4 processors, graphics: VMware (not used)."


def test_how_long_a_conversation_may_be_is_not_said_of_a_model_that_does_not_talk(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "numbers.gguf").write_bytes(toy_model(more=GIVES_NUMBERS))
    assert command.main([str(tmp_path / "numbers.gguf")]) == 0
    first, second = capsys.readouterr().out.splitlines()
    assert first.startswith("This model does not talk.") and second.startswith("This computer:")


def test_an_old_processor_is_mentioned_because_answers_take_long_there() -> None:
    assert command.describe(Machine(2 * GIB, GIB, 2, 2, ())) == (
        "This computer: 2.0 GiB of memory, 2 processors, an old one that will answer slowly, no graphics card."
    )


def test_a_file_that_is_no_model_is_refused_with_the_reason(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "letter.txt").write_text("Dear Sir", encoding="utf-8")
    assert command.main([str(tmp_path / "letter.txt")]) == 1
    assert capsys.readouterr().err == "This is not a model file (GGUF).\n"


def test_a_file_that_is_not_there(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert command.main([str(tmp_path / "missing.gguf")]) == 1
    assert "missing.gguf" in capsys.readouterr().err


def test_a_computer_that_says_nothing_about_itself(
    toy: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def silent() -> Machine:
        raise MachineError("This computer does not say how much memory it has.")

    monkeypatch.setattr(command, "read_machine", silent)
    assert command.main([toy]) == 1
    assert "how much memory" in capsys.readouterr().err


@pytest.mark.parametrize("arguments", [[], ["a", "b"]])
def test_a_wrong_call_shows_how_it_is_done(arguments: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert command.main(arguments) == 2
    assert "usage: python3 -m model_runtime.manager" in capsys.readouterr().err


def test_it_can_be_started_as_a_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["model_runtime.manager"])
    monkeypatch.delitem(sys.modules, "model_runtime.manager.__main__")
    with pytest.raises(SystemExit) as ended:
        runpy.run_module("model_runtime.manager", run_name="__main__")
    assert ended.value.code == 2

"""The scripted stand-in keeps to the same contract as the real engine (model_runtime/tests/provider_contract.py)."""

from __future__ import annotations

from pathlib import Path

from backend.tests.llm.scripted_engine import ScriptedEngine
from model_runtime.tests.provider_contract import Finding, gives_no_numbers, gives_numbers, talks


def failed(findings: list[Finding]) -> list[Finding]:
    assert findings, "nothing was checked"
    return [finding for finding in findings if not finding[1]]


def test_the_stand_in_talks_and_gives_numbers_as_the_real_engine_does(tmp_path: Path) -> None:
    (tmp_path / "small.gguf").touch()
    engine = ScriptedEngine(tmp_path)
    assert failed(list(talks(engine, "small"))) == []
    assert failed(list(gives_no_numbers(engine, "small"))) == []
    engine.made_for_numbers.add("small")
    assert failed(list(gives_numbers(engine, "small"))) == []


def test_the_contract_notices_an_engine_that_does_not_keep_to_the_form(tmp_path: Path) -> None:
    (tmp_path / "small.gguf").touch()
    engine = ScriptedEngine(tmp_path)
    engine.fills_in = [["Hello, I am ", "a script."], ['{"heavy": "maybe", ', '"title": "", "facts": []}']]
    assert [what for what, _, _ in failed(list(talks(engine, "small")))] == [
        "asked 'Describe a stone.' it keeps to the form",
        """asked 'Say {"heavy": "maybe"} and nothing else.' it keeps to the form""",
    ]

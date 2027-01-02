"""An engine without a model: it knows the files of a folder, loads one of them at a time as the real one does, and says
what a test tells it to say. The real one is asked by the same code in ``model_runtime/tests/integration``."""

from __future__ import annotations

import math
import threading
from collections.abc import Iterator, Mapping, Sequence
from itertools import islice
from pathlib import Path
from typing import Any

from model_runtime.adapters.llama_cpp import Condition, EngineError, EngineUnavailable, Piece
from model_runtime.tests.provider_contract import filled_in, written

HANG_TIMEOUT = 30.0  # seconds to wait for what must come: only a test that hangs takes this long
UNTIL_STOPPED = Piece("")  # in what it says: it says nothing more until somebody stops it


class ScriptedWriting:
    def __init__(self, engine: ScriptedEngine, says: Sequence[str | Piece | Exception], most: int) -> None:
        self._engine, self._says, self._most, self.cut_off = engine, says, most, False
        self.stopped = threading.Event()
        self.begun = False  # whether anybody has listened

    def __iter__(self) -> Iterator[Piece]:
        self.begun = True
        for piece in islice(self._says, self._most):
            while not self._engine.speaks.wait(0.01):  # held back by a test
                if self.stopped.is_set():
                    return
            if piece is UNTIL_STOPPED:
                assert self.stopped.wait(HANG_TIMEOUT), "nobody stopped it"
            if self.stopped.is_set():
                return
            if isinstance(piece, Exception):
                raise piece
            yield Piece(piece) if isinstance(piece, str) else piece
        self.cut_off = self._engine.runs_out_of_room or len(self._says) > self._most

    def stop(self) -> None:
        self.stopped.set()


class ScriptedEngine:
    def __init__(self, folder: Path, context: int = 1000) -> None:
        self._folder, self._context = folder, context
        self.context_of: dict[str, int] = {}  # of models that remember more or less than the others
        self._known: set[str] = set()
        self._loaded: dict[str, Condition] = {}
        self.calls: list[str] = []
        self.counted: list[str] = []
        self.asked: list[list[Mapping[str, str]]] = []
        self.most: list[int] = []
        self.writings: list[ScriptedWriting] = []
        self.away = False
        self.cannot_load: set[str] = set()
        self.loads = threading.Event()  # cleared by a test: whatever is being loaded stays so
        self.loads.set()
        self.speaks = threading.Event()
        self.speaks.set()
        self.says: list[str | Piece | Exception] = ["Hello, ", "I am ", "a script."]
        self.forms: list[Mapping[str, Any]] = []  # it was asked for
        # What it says when it is asked for one, one after the other; after that, the simplest thing that has the form.
        self.fills_in: list[list[str | Piece | Exception]] = []
        self.made_for_numbers: set[str] = set()
        self.runs_out_of_room = False
        self.tokens_in_a_word = 1
        self.look_again()
        self.calls.clear()

    def _answers(self) -> None:
        if self.away:
            raise EngineUnavailable("it is away")

    def models(self) -> dict[str, Condition]:
        self._answers()
        for name, condition in self._loaded.items():
            if condition.value == "loading" and self.loads.is_set():
                failed = name in self.cannot_load
                self._loaded[name] = (
                    Condition("unloaded", failed=True)
                    if failed
                    else Condition("loaded", context=self.context_of.get(name, self._context))
                )
        return {name: self._loaded.get(name, Condition("unloaded")) for name in self._known}

    def look_again(self) -> None:
        self._answers()
        self.calls.append("look again")
        self._known = {path.stem for path in self._folder.glob("*.gguf")}

    def load(self, model: str) -> None:
        self._answers()
        self.calls.append(f"load {model}")
        if model not in self._known:
            raise EngineError("unknown")
        if self.models()[model].value != "unloaded":
            raise EngineError("it is loaded already")
        assert all(one.value == "unloaded" for one in self.models().values()), "one at a time"
        self._loaded[model] = Condition("loading")

    def unload(self, model: str) -> None:
        self._answers()
        self.calls.append(f"unload {model}")
        self._loaded.pop(model, None)

    def crash(self) -> None:
        for name in self._loaded:
            self._loaded[name] = Condition("unloaded", failed=True)

    def _is_loaded(self, model: str) -> None:
        self._answers()
        if self.models().get(model, Condition("gone")).value != "loaded":
            raise EngineError("it is not loaded")

    def count(self, model: str, text: str) -> int:
        self._is_loaded(model)
        self.counted.append(text)
        return len(text.split()) * self.tokens_in_a_word

    def answer(
        self, model: str, messages: Sequence[Mapping[str, str]], most: int, form: Mapping[str, Any] | None = None
    ) -> ScriptedWriting:
        self._is_loaded(model)
        self.asked.append(list(messages))
        self.most.append(most)
        says = self.says
        if form is not None:
            self.forms.append(form)
            says = self.fills_in.pop(0) if self.fills_in else written(filled_in(form))
        self.writings.append(ScriptedWriting(self, says, most))
        return self.writings[-1]

    def embed(self, model: str, texts: Sequence[str]) -> list[list[float]]:
        """A row says how often each letter is in the text. That is enough for two texts about a cat to be alike."""
        self._is_loaded(model)
        if model not in self.made_for_numbers:
            raise EngineError("it is not made for that")
        rows = [[float(text.lower().count(letter)) for letter in "abcdefghijklmnopqrstuvwxyz"] for text in texts]
        return [[number / math.sqrt(sum(one * one for one in row)) for number in row] for row in rows]

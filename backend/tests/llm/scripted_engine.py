"""An engine without a model: it knows the files of a folder, loads one of them at a time as the real one does, and says
what a test tells it to say. The real one is asked by the same code in ``model_runtime/tests/integration``."""

from __future__ import annotations

import threading
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

from model_runtime.adapters.llama_cpp import Condition, EngineError, EngineUnavailable, Piece

HANG_TIMEOUT = 30.0  # seconds to wait for what must come: only a test that hangs takes this long
UNTIL_STOPPED = Piece("")  # in what it says: it says nothing more until somebody stops it


class ScriptedWriting:
    def __init__(self, engine: ScriptedEngine) -> None:
        self._engine, self.cut_off = engine, False
        self.stopped = threading.Event()

    def __iter__(self) -> Iterator[Piece]:
        for piece in self._engine.says:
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
        self.cut_off = self._engine.runs_out_of_room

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

    def count(self, model: str, text: str) -> int:
        self._answers()
        assert self._loaded[model].value == "loaded"
        self.counted.append(text)
        return len(text.split()) * self.tokens_in_a_word

    def answer(self, model: str, messages: Sequence[Mapping[str, str]], most: int) -> ScriptedWriting:
        assert self._loaded[model].value == "loaded"
        self.asked.append(list(messages))
        self.most.append(most)
        self.writings.append(ScriptedWriting(self))
        return self.writings[-1]

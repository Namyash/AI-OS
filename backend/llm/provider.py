"""What the rest of the system knows about whatever runs a model. The one for the engine on the image is
``model_runtime/adapters/llama_cpp.py``; a stand-in for the tests is in ``backend/tests/llm/scripted_engine.py``."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Protocol

from model_runtime.adapters.llama_cpp import Condition, Piece


class Writing(Protocol):
    """An answer while it is being written. ``stop`` may be called from any thread, and more than once."""

    cut_off: bool

    def __iter__(self) -> Iterator[Piece]: ...

    def stop(self) -> None: ...


class ModelProvider(Protocol):
    """All of it raises ``EngineError`` when it does not work, and ``EngineUnavailable`` when nobody answers."""

    def models(self) -> Mapping[str, Condition]: ...

    def look_again(self) -> None: ...

    def load(self, model: str) -> None: ...

    def unload(self, model: str) -> None: ...

    def count(self, model: str, text: str) -> int: ...

    def answer(self, model: str, messages: Sequence[Mapping[str, str]], most: int) -> Writing: ...

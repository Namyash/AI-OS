"""What the rest of the system knows about whatever runs a model. The one for the engine on the image is
``model_runtime/adapters/llama_cpp.py``, which says more about each of these; a stand-in for the tests is in
``backend/tests/llm/scripted_engine.py``. ``model_runtime/tests/provider_contract.py`` holds both to the same rules.

What a single model is able to do, the library knows (library.py): whether it can talk at all, and how it did when it
was tried (trial.py).
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any, Protocol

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

    def answer(
        self, model: str, messages: Sequence[Mapping[str, str]], most: int, form: Mapping[str, Any] | None = None
    ) -> Writing: ...

    def embed(self, model: str, texts: Sequence[str]) -> list[list[float]]: ...

"""Tries the model that has just been loaded, once, with a few tasks (tasks.py), and stores how it did.

It happens behind the back of the person: they can talk to the model at once, and whatever they want goes first. Then
the trial ends, and goes on with the next task when the model is loaded again. By then the engine has nothing of a
conversation in mind that it would have to read once more.
"""

from __future__ import annotations

import logging
import threading

from backend.llm.assistant import InUse
from backend.llm.library import Library
from backend.llm.provider import ModelProvider, Writing
from backend.llm.tasks import FORM, INSTRUCTIONS, LONGEST_ANSWER, TASKS, Task, Tried
from backend.llm.turn import Turn
from model_runtime.adapters.llama_cpp import EngineError, EngineUnavailable

logger = logging.getLogger(__name__)


class _Asking:
    """One run of the trial, which another thread can end."""

    def __init__(self, engine: ModelProvider, model: InUse) -> None:
        self._engine, self._model = engine, model
        self._over = threading.Event()
        self._writing: Writing | None = None

    def give_way(self) -> None:
        self._over.set()
        if (writing := self._writing) is not None:
            writing.stop()

    def ask(self, task: Task) -> str | None:
        """What the model answers; None when a person wants it."""
        messages = [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": task.text}]
        self._writing = self._engine.answer(self._model.engine_name, messages, LONGEST_ANSWER, FORM)
        if self._over.is_set():
            return None
        said = "".join(piece.text for piece in self._writing)
        return None if self._over.is_set() else said


class Trial:
    def __init__(self, engine: ModelProvider, library: Library, turn: Turn) -> None:
        self._engine, self._library, self._turn = engine, library, turn

    def run(self, model: InUse) -> None:
        """Ask what has not been asked yet. Returns when that is done, or when a person wants the model."""
        asking = _Asking(self._engine, model)
        try:
            tried = self._library.tried(model.file)
            if tried.is_complete or not self._turn.take_aside(asking.give_way):
                return
            try:
                self._go_on(model, tried, asking)
            finally:
                self._turn.give_back()
        except Exception:  # one can talk to the model all the same
            logger.exception("a model could not be tried")

    def _go_on(self, model: InUse, tried: Tried, asking: _Asking) -> None:
        for task in TASKS[tried.asked :]:
            try:
                said = asking.ask(task)
            except EngineError as error:
                logger.error("a model could not be tried: %s", error)
                if isinstance(error, EngineUnavailable) and not self._has_ended(model):
                    return  # that says nothing about the model
                # Its program has ended, or the engine cannot force the form on it. It must not come to that every time.
                self._library.remember_tried(model.file, tried.given_up())
                return
            if said is None:
                return
            tried = tried.with_answer(task, said)
            self._library.remember_tried(model.file, tried)
        logger.info("a model was tried", extra={"asked": tried.asked, "kept": tried.kept, "right": tried.right})

    def _has_ended(self, model: InUse) -> bool:
        try:
            condition = self._engine.models().get(model.engine_name)
        except EngineError:  # then it is the engine that does not answer
            return False
        return condition is None or condition.value != "loaded"

"""Which model is in use: loads it, switches it, notices when it has crashed, and loads the last one again after a
restart.

The engine does the loading, one model at a time (docs/architecture/LOCAL_AI_DESIGN.md, decisions 2 and 8). Here is what
it does not know: what the person wants, and what to say when it does not work.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from backend.core.errors import ModelRefused
from backend.database import migrate
from backend.llm.library import ENDING, Library, LocalModel
from backend.llm.provider import ModelProvider
from model_runtime.adapters.llama_cpp import Condition, EngineError, EngineUnavailable

logger = logging.getLogger(__name__)

# A model that crashes is loaded again so often. After that something is wrong that another try does not cure.
MOST_CRASHES = 3
# Reading a large model from a slow disk takes minutes; what takes longer than this is not coming any more.
LOADING_SECONDS = 1800.0
LOOK_AGAIN_SECONDS = 0.5
STARTING_SECONDS = 120.0  # how long the engine may take to start with the machine
# The engine says only that it did not work. New kinds of models appear all the time, and it knows those of its own day.
NOT_LOADED = "It could not be loaded. It may be too new for this system, damaged, or too large for the free memory."

_GONE = Condition("gone")

type AssistantState = Literal["none", "loading", "ready", "failed", "unavailable"]


@dataclass(frozen=True, slots=True)
class InUse:
    """What is loaded, or being loaded, and how that is going."""

    state: AssistantState = "none"
    file: str = ""
    name: str = ""
    message: str = ""

    @property
    def engine_name(self) -> str:
        return self.file.removesuffix(ENDING)


class Assistant:
    def __init__(
        self,
        engine: ModelProvider,
        library: Library,
        database: Path,
        when_ready: Callable[[InUse], None] = lambda _model: None,
        pause: Callable[[float], None] = time.sleep,
    ) -> None:
        """``when_ready`` is called whenever a model has been loaded. It may take as long as it likes."""
        self._engine, self._library, self._database, self._pause = engine, library, database, pause
        self._when_ready = when_ready
        self._lock = threading.Lock()
        self._now = InUse()
        self._wish = 0  # goes up with everything the person wants: whoever works on an older wish stops
        self._crashes = 0

    # ------------------------------------------------------------------------------------------ asking
    def look(self) -> InUse:
        """How it is at this moment. A model that has crashed is loaded again with this."""
        with self._lock:
            now, wish = self._now, self._wish
        if now.state == "loading":
            return now
        try:
            condition = self._engine.models().get(now.engine_name)
        except EngineError:
            return replace(now, state="unavailable", message="The engine for AI models does not answer.")
        if now.state != "ready" or (condition is not None and condition.value == "loaded"):
            return now
        with self._lock:
            if wish != self._wish:  # somebody else was faster
                return self._now
            self._crashes += 1
            logger.error("the model in use has ended by itself", extra={"crashes": self._crashes})
            if self._crashes > MOST_CRASHES:
                self._now = replace(now, state="failed", message="It has ended by itself again and again.")
                return self._now
            return self._begin(now.file, now.name, "It has ended by itself and is being loaded again.")

    def context(self) -> int:
        """How many tokens the loaded model can remember."""
        condition = self._engine.models().get(self._now.engine_name)
        if condition is None or condition.context is None:
            raise EngineUnavailable("the model is not loaded any more")
        return condition.context

    # ------------------------------------------------------------------------------------------ what the person wants
    def use(self, file: str) -> InUse:
        """Load this model, whatever is loaded now. ``ModelRefused`` when that cannot work."""
        models = self._library.models()
        model = next((one for one in models if one.file == file), None)
        if model is None:
            raise ModelRefused("not-there", "This model is not here any more.")
        if model.context_length is None:
            raise ModelRefused("unusable", model.message)
        if model.fit == "too large":
            raise ModelRefused("too-large", f"{model.message}{_instead_of(model, models)}")
        with self._lock:
            self._crashes = 0
            return self._begin(model.file, model.name, "")

    def stop_using(self) -> InUse:
        with self._lock:
            self._wish += 1
            before, self._now = self._now, InUse()
        self._remember(None)
        if before.file:
            try:
                self._engine.unload(before.engine_name)
            except EngineError as error:  # then it is not loaded either, or will be unloaded before the next one
                logger.warning("a model could not be unloaded: %s", error)
        return self._now

    def resume(self) -> None:
        """Load the model that was in use when the machine was switched off. Takes until the engine has started."""
        try:
            last = self._last()
            deadline = time.monotonic() + STARTING_SECONDS
            while last is not None:
                try:
                    self._engine.models()
                except EngineError:
                    if time.monotonic() > deadline:
                        return
                    self._pause(LOOK_AGAIN_SECONDS)
                    continue
                if self._wish == 0:  # otherwise the person was faster
                    self.use(last)
                return
        except ModelRefused as refusal:
            logger.info("the last model is not loaded again: %s", refusal.reason)
        except (sqlite3.Error, OSError) as error:
            logger.error("the last model is not known: %s", error)

    # ------------------------------------------------------------------------------------------ the work
    def _begin(self, file: str, name: str, message: str) -> InUse:
        """Start loading. Whoever calls this has the lock."""
        self._wish += 1
        self._now = InUse("loading", file, name, message)
        threading.Thread(target=self._load, args=(self._wish, self._now), name="load", daemon=True).start()
        return self._now

    def _load(self, wish: int, wanted: InUse) -> None:
        try:
            # Should the machine stop in the middle of this, it must not try the same again at every start.
            self._remember(None)
            condition = self._bring_up(wish, wanted.engine_name)
            if condition is not None and condition.value == "loaded":
                self._remember(wanted.file)
                end = replace(wanted, state="ready", message="")
            else:
                end = replace(wanted, state="failed", message=NOT_LOADED)
        except EngineUnavailable as error:
            logger.error("a model could not be loaded: %s", error)
            end = replace(wanted, state="failed", message="The engine for AI models did not answer.")
        except EngineError as error:
            logger.error("a model could not be loaded: %s", error)
            end = replace(wanted, state="failed", message=NOT_LOADED)
        except Exception:  # the page would wait for the end of this without end
            logger.exception("loading a model failed unexpectedly")
            end = replace(wanted, state="failed", message="Something went wrong while it was being loaded.")
        with self._lock:
            if wish != self._wish:
                return
            self._now = end
        if end.state == "ready":
            self._when_ready(end)

    def _bring_up(self, wish: int, wanted: str) -> Condition | None:
        """Have the engine load it, once it has got rid of any other. None when somebody wants something else by now."""
        deadline = time.monotonic() + LOADING_SECONDS
        for name, condition in self._engine.models().items():
            if name != wanted and condition.value != "unloaded":
                self._engine.unload(name)
        while any(name != wanted and one.value != "unloaded" for name, one in self._engine.models().items()):
            if not self._goes_on(wish, deadline):
                return None
        if wanted not in self._engine.models():
            self._engine.look_again()
        if self._engine.models().get(wanted, _GONE).value not in {"loading", "loaded"}:  # as after a restart of ours
            self._engine.load(wanted)
        while (condition := self._engine.models().get(wanted, _GONE)).value == "loading":
            if not self._goes_on(wish, deadline):
                return None
        return condition

    def _goes_on(self, wish: int, deadline: float) -> bool:
        self._pause(LOOK_AGAIN_SECONDS)
        return wish == self._wish and time.monotonic() < deadline

    # ------------------------------------------------------------------------------------------ over a restart
    def _remember(self, file: str | None) -> None:
        database = migrate.connect(self._database, create=False)
        try:
            database.execute(
                "UPDATE model_configs SET last_loaded_at = CASE WHEN source = ? THEN ? END WHERE runtime = 'llama.cpp'",
                (file, time.time_ns() // 1_000_000),
            )
        finally:
            database.close()

    def _last(self) -> str | None:
        database = migrate.connect(self._database, create=False)
        try:
            row = database.execute(
                "SELECT source FROM model_configs WHERE runtime = 'llama.cpp' AND last_loaded_at IS NOT NULL"
            ).fetchone()
            return row[0] if row else None
        finally:
            database.close()


def _instead_of(model: LocalModel, models: list[LocalModel]) -> str:
    """The largest one that fits: the larger a model, the more it can do."""
    fitting = [one for one in models if one.fit == "fits"] or [one for one in models if one.fit == "tight"]
    best = max(fitting, key=lambda one: one.size_bytes, default=None)
    return f" {best.name} is here and fits." if best is not None and best.file != model.file else ""

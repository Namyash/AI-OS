"""A computer with models, a database and a scripted engine: what the tests of the assistant and of talking share."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from backend.database import migrate
from backend.llm.assistant import Assistant, InUse
from backend.llm.library import Library
from backend.llm.talk import Talk
from backend.llm.trial import Trial
from backend.llm.turn import Turn
from backend.memory.conversations import Conversations
from backend.tests.llm.scripted_engine import HANG_TIMEOUT, ScriptedEngine
from model_runtime.manager.machine import Machine
from model_runtime.tests.toy_model import toy_model

GIB = 1024**3
TOY = toy_model()


class Place:
    def __init__(self, base: Path, *models: str, tries_them: bool = False) -> None:
        """``tries_them``: whether every model is given its tasks once it is loaded."""
        self.folder, self.database, self.tries_them = base / "models", base / "pai.sqlite3", tries_them
        self.folder.mkdir(parents=True)
        connection = migrate.connect(self.database)
        migrate.apply_migrations(connection)
        connection.close()
        for name in models:
            self.put(name)
        self.machine = Machine(8 * GIB, 5 * GIB, 4, 3, ())
        self.library = Library(self.folder, self.database, lambda: self.machine)
        self.engine = ScriptedEngine(self.folder)
        self.restart()

    def put(self, name: str, content: bytes = TOY) -> None:
        (self.folder / f"{name}.gguf").write_bytes(content.replace(b"Toy model", f"The {name}".ljust(9)[:9].encode()))

    def restart(self) -> None:
        """As after a restart of the backend: only the database and the engine remember anything."""
        self.turn = Turn()
        self.assistant = Assistant(
            self.engine,
            self.library,
            self.database,
            when_ready=Trial(self.engine, self.library, self.turn).run if self.tries_them else lambda _model: None,
            pause=lambda _seconds: time.sleep(0.001),
        )
        self.conversations = Conversations(self.database)
        self.talk = Talk(self.engine, self.assistant, self.conversations, self.turn)

    def use(self, name: str) -> InUse:
        self.assistant.use(f"{name}.gguf")
        return self.settled()

    def settled(self) -> InUse:
        wait_for(lambda: self.assistant.look().state != "loading", "the end of loading")
        return self.assistant.look()

    def rows(self, statement: str) -> list[tuple]:
        connection = migrate.connect(self.database, create=False)
        try:
            return connection.execute(statement).fetchall()
        finally:
            connection.close()

    def remembered(self) -> list[str]:
        return [file for (file,) in self.rows("SELECT source FROM model_configs WHERE last_loaded_at IS NOT NULL")]


def wait_for(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + HANG_TIMEOUT
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.002)

"""The local models: what lies in the folder of the store, and what only the database can remember about it.

The folder says which models there are, and a list in it their checksums; the store alone changes it
(model_runtime/store). The database gives each of them an id, so that a conversation can say with which one it was held.
Both are brought in step whenever somebody asks for the list, so there is no moment at which they could have drifted
apart.
"""

from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend.core.ids import new_id
from backend.database import migrate
from model_runtime.manager.checksum_list import LIST, read_list
from model_runtime.manager.fit import judge
from model_runtime.manager.machine import Machine, MachineError, read_machine
from model_runtime.manager.model_build import ModelBuild
from model_runtime.manager.model_file import ModelFileError, read_head

ENDING = ".gguf"

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class LocalModel:
    file: str  # its name in the folder: what the store, the engine and this list call it
    name: str  # what it calls itself
    size_bytes: int
    context_length: int | None  # tokens: the longest conversation it was made for
    sha256: str | None
    added_at: int  # milliseconds
    fit: str | None  # whether it fits into the memory now; None when that cannot be said
    message: str  # the same for a person, or what is wrong with it


@dataclass(frozen=True, slots=True)
class _File:
    """What a file says about itself."""

    size: int
    changed: int  # nanoseconds
    name: str
    build: ModelBuild | None  # None when it is not a model that can be used; ``problem`` says why
    problem: str
    passing: bool  # whether the problem may be gone the next time somebody looks

    @property
    def added_at(self) -> int:
        """When it came, in milliseconds. Nothing is written into it afterwards."""
        return self.changed // 1_000_000


class Library:
    def __init__(self, folder: Path, database: Path, machine: Callable[[], Machine] = read_machine) -> None:
        self._folder, self._database, self._machine = folder, database, machine
        self._files: dict[str, _File] = {}  # kept, because reading one takes a moment and it does not change
        # Whoever has looked into the folder must also have written what they saw before the next one looks: with an old
        # view of it they would forget what somebody else has just remembered.
        self._one_at_a_time = threading.Lock()

    def models(self) -> list[LocalModel]:
        """Every model that is here now. ``OSError`` when the folder cannot be read, ``sqlite3.Error`` when the database
        cannot. Whatever is wrong with a single file is said about that file: the others are listed all the same."""
        with self._one_at_a_time:
            self._files = self._look()
            kept = self._bring_in_step()
            found = []
            for name, file in self._files.items():
                fit, message = self._judge(file)
                length = file.build.context if file.build else None
                found.append(
                    LocalModel(name, file.name, file.size, length, kept.get(name), file.added_at, fit, message)
                )
            return found

    def _look(self) -> dict[str, _File]:
        files = {}
        with os.scandir(self._folder) as entries:
            for entry in sorted(entries, key=lambda entry: entry.name):
                if entry.name.endswith(ENDING) and entry.is_file(follow_symlinks=False):
                    with contextlib.suppress(FileNotFoundError):  # it was deleted at this very moment
                        facts, known = entry.stat(follow_symlinks=False), self._files.get(entry.name)
                        as_before = known and (known.size, known.changed) == (facts.st_size, facts.st_mtime_ns)
                        if known and as_before and not known.passing:
                            files[entry.name] = known
                        else:
                            files[entry.name] = _read(Path(entry.path), facts)
        return files

    def _checksums(self) -> dict[str, str]:
        """What the store has written down. When that cannot be read, the database still knows most of them."""
        try:
            return dict(read_list((self._folder / LIST).read_bytes()))
        except FileNotFoundError:
            return {}
        except OSError as error:
            logger.error("the checksums of the models cannot be read: %s", error.strerror)
            return {}

    def _judge(self, file: _File) -> tuple[str | None, str]:
        if file.build is None:
            return None, file.problem
        try:
            answer = judge(file.build, self._machine())
        except MachineError as error:
            return None, str(error)
        except Exception:  # a mistake of ours about one file must not hide the others, nor the button to delete it
            logger.exception("a model could not be judged")
            return None, "Whether it fits cannot be said."
        return answer.fit.value, answer.in_words("This model")

    # ------------------------------------------------------------------------------------------------- the database
    def _bring_in_step(self) -> dict[str, str | None]:
        """Remember what is new, forget what is gone, and return the checksums that are known, by file."""
        checksums = self._checksums()
        connection = migrate.connect(self._database, create=False)
        try:
            connection.execute("BEGIN IMMEDIATE")
            kept: dict[str, str | None] = {}
            for name, added_at, sha256 in connection.execute(
                "SELECT source, created_at, sha256 FROM model_configs WHERE runtime = 'llama.cpp'"
            ).fetchall():
                file = self._files.get(name)
                if file is not None and file.added_at == added_at:
                    kept[name] = sha256
                else:  # it is gone, or another one has come under its name
                    _forget(connection, name)
            for name, file in self._files.items():
                said = checksums.get(name)
                if file.build is not None and name not in kept:
                    _remember(connection, name, file, file.build.context, said)
                    kept[name] = said
                elif name in kept and kept[name] is None and said is not None:
                    _add_checksum(connection, name, said)
                    kept[name] = said
            connection.execute("COMMIT")
            return kept
        finally:  # what was not committed is undone with this
            connection.close()


def _remember(connection: sqlite3.Connection, name: str, file: _File, context: int, sha256: str | None) -> None:
    connection.execute(
        "INSERT INTO model_configs (id, name, runtime, source, sha256, context_length, created_at)"
        " VALUES (?, ?, 'llama.cpp', ?, ?, ?, ?)",
        (new_id(), file.name, name, sha256, context, file.added_at),
    )


def _forget(connection: sqlite3.Connection, name: str) -> None:
    """Conversations with it stay: a message has its own note of the model's name."""
    connection.execute("DELETE FROM model_configs WHERE runtime = 'llama.cpp' AND source = ?", (name,))


def _add_checksum(connection: sqlite3.Connection, name: str, sha256: str) -> None:
    connection.execute("UPDATE model_configs SET sha256 = ? WHERE runtime = 'llama.cpp' AND source = ?", (sha256, name))


def _read(path: Path, facts: os.stat_result) -> _File:
    name, build, problem, passing = path.name.removesuffix(ENDING), None, "", False
    try:
        with path.open("rb") as file:
            head = read_head(file)
        build, name = ModelBuild.of(head), head.title or name
    except ModelFileError as error:
        problem = str(error)
    except FileNotFoundError:
        raise
    except OSError:
        problem, passing = "The file of this model cannot be read.", True
    except Exception:  # see _judge
        logger.exception("a model file could not be understood")
        problem = "This model cannot be used."
    return _File(facts.st_size, facts.st_mtime_ns, name, build, problem, passing)

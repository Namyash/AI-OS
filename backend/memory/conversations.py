"""The conversations, as they lie in the database. Every question is stored before the model sees it, and an answer
while it is being written, so that a power failure costs a few words at most."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from backend.core.ids import new_id
from backend.database import migrate

MOST_LISTED = 200
TITLE_LENGTH = 60

type Role = Literal["user", "assistant"]
type State = Literal["complete", "stopped", "failed"]


class NoSuchConversation(LookupError):
    """It was deleted, or never there."""


@dataclass(frozen=True, slots=True)
class Conversation:
    id: str
    title: str
    updated_at: int  # milliseconds


@dataclass(frozen=True, slots=True)
class Message:
    id: str
    role: Role
    content: str
    created_at: int  # milliseconds
    model_name: str | None = None
    state: State = "complete"


def title_of(question: str) -> str:
    """What a conversation is called: how it began, in one line."""
    words = " ".join("".join(letter if letter.isprintable() else " " for letter in question).split())
    if len(words) <= TITLE_LENGTH:
        return words or "Conversation"
    return f"{words[:TITLE_LENGTH].rpartition(' ')[0] or words[:TITLE_LENGTH]} ..."


class Conversations:
    def __init__(self, database: Path) -> None:
        self._database = database

    # ------------------------------------------------------------------------------------------ reading
    def all(self) -> list[Conversation]:
        """The newest first."""
        with self._transaction() as database:
            found = database.execute(
                "SELECT id, title, updated_at FROM conversations ORDER BY updated_at DESC, id DESC LIMIT ?",
                (MOST_LISTED,),
            )
            return [Conversation(id, title or "Conversation", updated_at) for id, title, updated_at in found]

    def one(self, conversation: str) -> tuple[Conversation, list[Message]]:
        with self._transaction() as database:
            messages = database.execute(
                "SELECT id, role, content, created_at, model_name, state FROM messages"
                " WHERE conversation_id = ? AND role IN ('user', 'assistant') ORDER BY seq",
                (conversation,),
            )
            return _find(database, conversation), [Message(*row) for row in messages]

    # ------------------------------------------------------------------------------------------ writing
    def ask(self, conversation: str | None, question: str) -> tuple[Conversation, Message]:
        """Store a question; without a conversation it begins a new one."""
        now = _now()
        with self._transaction() as database:
            if conversation is None:
                conversation = new_id()
                database.execute(
                    "INSERT INTO conversations (id, user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (conversation, _owner(database, now), title_of(question), now, now),
                )
            message = Message(new_id(), "user", question, now)
            _store(database, conversation, message)
            return _find(database, conversation), message

    def answer(self, conversation: str, message: Message, model_file: str) -> None:
        """Store an answer, or what there is of it so far. That its conversation was deleted meanwhile is no mistake."""
        with self._transaction() as database:
            try:
                _store(database, conversation, message, model_file)
            except NoSuchConversation:
                return

    def delete(self, conversation: str) -> None:
        with self._transaction() as database:
            database.execute("DELETE FROM conversations WHERE id = ?", (conversation,))

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        database = migrate.connect(self._database, create=False)
        try:
            database.execute("BEGIN IMMEDIATE")
            yield database
            database.execute("COMMIT")
        finally:  # what was not committed is undone with this
            database.close()


def _now() -> int:
    return time.time_ns() // 1_000_000


def _owner(database: sqlite3.Connection, now: int) -> str:
    """There is one person so far; who it is will be asked one day (step M2.8 of the plan)."""
    if found := database.execute("SELECT id FROM users ORDER BY created_at, id LIMIT 1").fetchone():
        return found[0]
    owner = new_id()
    database.execute(
        "INSERT INTO users (id, username, display_name, created_at) VALUES (?, 'owner', 'Owner', ?)", (owner, now)
    )
    return owner


def _find(database: sqlite3.Connection, conversation: str) -> Conversation:
    row = database.execute("SELECT id, title, updated_at FROM conversations WHERE id = ?", (conversation,)).fetchone()
    if row is None:
        raise NoSuchConversation(conversation)
    return Conversation(row[0], row[1] or "Conversation", row[2])


def _store(database: sqlite3.Connection, conversation: str, message: Message, model_file: str | None = None) -> None:
    """A new message at the end of its conversation, or the new state of one that is there."""
    _find(database, conversation)
    changed = database.execute(
        "UPDATE messages SET content = ?, state = ? WHERE id = ?", (message.content, message.state, message.id)
    )
    if changed.rowcount == 0:
        database.execute(
            "INSERT INTO messages"
            " (id, conversation_id, seq, role, content, model_config_id, model_name, state, created_at)"
            " VALUES (?, ?, (SELECT coalesce(max(seq) + 1, 0) FROM messages WHERE conversation_id = ?), ?, ?,"
            " (SELECT id FROM model_configs WHERE runtime = 'llama.cpp' AND source = ?), ?, ?, ?)",
            (message.id, conversation, conversation, message.role, message.content, model_file, message.model_name,
             message.state, message.created_at),
        )  # fmt: skip
    database.execute("UPDATE conversations SET updated_at = max(updated_at, ?) WHERE id = ?", (_now(), conversation))

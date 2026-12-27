"""The conversations in the database: their order, their names, and what is left when one is deleted."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.database import migrate
from backend.memory import conversations as module
from backend.memory.conversations import Conversations, Message, NoSuchConversation, title_of


@pytest.fixture
def database(tmp_path: Path) -> Path:
    path = tmp_path / "pai.sqlite3"
    connection = migrate.connect(path)
    migrate.apply_migrations(connection)
    connection.close()
    return path


@pytest.fixture
def conversations(database: Path, monkeypatch: pytest.MonkeyPatch) -> Conversations:
    now = iter(range(1_000, 100_000))
    monkeypatch.setattr(module, "_now", lambda: next(now))
    return Conversations(database)


@pytest.mark.parametrize(
    ("question", "title"),
    [
        ("Who are you?", "Who are you?"),
        ("  Two\nlines \t and a \x1b sign ", "Two lines and a sign"),
        ("word " * 40, "word " * 11 + "word ..."),
        ("x" * 100, "x" * 60 + " ..."),
        ("\u200b", "Conversation"),
    ],
)
def test_a_conversation_is_called_as_it_began(question: str, title: str) -> None:
    assert title_of(question) == title


def test_the_one_that_was_used_last_comes_first(conversations: Conversations) -> None:
    first, question = conversations.ask(None, "First")
    second, _ = conversations.ask(None, "Second")
    assert [one.title for one in conversations.all()] == ["Second", "First"]
    conversations.answer(first.id, Message("a", "assistant", "Yes", 5, "Small"), "small.gguf")
    assert [one.title for one in conversations.all()] == ["First", "Second"]
    found, messages = conversations.one(first.id)
    assert found.title == "First" and found.updated_at > second.updated_at
    assert messages == [question, Message("a", "assistant", "Yes", 5, "Small")]


def test_an_answer_grows_in_its_place(conversations: Conversations) -> None:
    conversation, _ = conversations.ask(None, "First")
    conversations.answer(conversation.id, Message("a", "assistant", "Ye", 5, "Small", "stopped"), "small.gguf")
    conversations.ask(conversation.id, "Second")
    conversations.answer(conversation.id, Message("a", "assistant", "Yes", 5, "Small"), "small.gguf")
    assert [(one.content, one.state) for one in conversations.one(conversation.id)[1]] == [
        ("First", "complete"),
        ("Yes", "complete"),
        ("Second", "complete"),
    ]


def test_what_is_deleted_is_gone_also_from_the_search(conversations: Conversations, database: Path) -> None:
    conversation, _ = conversations.ask(None, "A secret garden")
    kept, _ = conversations.ask(None, "Another garden")
    conversations.delete(conversation.id)
    conversations.delete(conversation.id)  # that it is gone already is fine
    assert [one.id for one in conversations.all()] == [kept.id]
    connection = migrate.connect(database, create=False)
    found = connection.execute("SELECT content FROM messages_fts WHERE messages_fts MATCH 'garden'").fetchall()
    connection.close()
    assert found == [("Another garden",)]


def test_a_conversation_that_is_not_there(conversations: Conversations) -> None:
    with pytest.raises(NoSuchConversation):
        conversations.one("missing")
    with pytest.raises(NoSuchConversation):
        conversations.ask("missing", "Hello?")
    conversations.answer("missing", Message("a", "assistant", "Yes", 5), "small.gguf")  # it was deleted meanwhile
    assert conversations.all() == []


def test_there_is_one_owner(conversations: Conversations, database: Path) -> None:
    for number in range(3):
        conversations.ask(None, f"Question {number}")
    connection = migrate.connect(database, create=False)
    assert connection.execute("SELECT count(*) FROM users").fetchone() == (1,)
    connection.close()

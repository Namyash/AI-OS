"""Every table and every rule of the schema, driven by the database's own description of itself.

``ROWS`` holds one valid row per table. What can be read from the schema (NOT NULL, column types, JSON columns, foreign
keys and what deleting a parent does) is checked for every table without listing it; the CHECK rules are listed in
``BROKEN``. A new table without a row here, or a new CHECK without a case, fails the first two tests.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from backend.database.migrate import MIGRATIONS_DIR, apply_migrations, connect

NOW = 1_700_000_000_000
HASH = "a" * 64

# In an order in which each row's parents come before it.
ROWS: dict[str, dict[str, Any]] = {
    "users": {"id": "u", "username": "sam", "display_name": "Sam", "created_at": NOW, "disabled_at": None},
    "app_settings": {"id": 1, "user_id": "u", "key": "theme", "value_json": '"dark"', "updated_at": NOW},
    "user_permissions": {
        "id": "p", "user_id": "u", "capability": "fs.read", "scope": "/home", "max_level": 2, "mode": "ask",
        "created_at": NOW, "expires_at": None,
    },
    "projects": {
        "id": "pr", "user_id": "u", "name": "Garden", "description": None, "created_at": NOW, "archived_at": None,
    },
    "model_configs": {
        "id": "mc", "name": "small", "runtime": "llama.cpp", "source": "/models/small.gguf", "sha256": HASH,
        "quantization": "Q4", "context_length": 4096, "capabilities_json": "{}", "is_cloud": 0,
        "disclosure_ack_at": None, "created_at": NOW, "last_loaded_at": None,
    },
    "conversations": {
        "id": "c", "user_id": "u", "project_id": "pr", "title": "Tea", "summary": None, "summary_updated_at": None,
        "created_at": NOW, "updated_at": NOW, "archived_at": None,
    },
    "tasks": {
        "id": "t", "user_id": "u", "conversation_id": "c", "project_id": "pr", "objective": "water the plants",
        "status": "running", "plan_json": "[]", "working_state_json": "{}", "result_summary": None, "error": None,
        "verification_status": "unverified", "created_at": NOW, "started_at": None, "finished_at": None,
        "updated_at": NOW,
    },
    "messages": {
        "id": "m", "conversation_id": "c", "seq": 0, "role": "user", "content": "hello garden",
        "model_config_id": "mc", "model_name": "small", "task_id": "t", "token_count": 2, "created_at": NOW,
        "state": "complete",
    },
    "task_steps": {
        "id": "s", "task_id": "t", "idx": 0, "description": "open the tap", "tool_name": "valve", "args_json": "{}",
        "permission_level": 2, "status": "pending", "attempt_count": 0, "verification_json": "{}",
        "started_at": None, "finished_at": None,
    },
    "approvals": {
        "id": "a", "task_id": "t", "step_id": "s", "tool_name": "valve", "operation_hash": HASH, "effective_level": 3,
        "preview_json": "{}", "tainted": 0, "status": "pending", "requested_at": NOW, "expires_at": NOW,
        "decided_at": None, "consumed_at": None,
    },
    "tool_executions": {
        "id": "e", "task_id": "t", "step_id": "s", "approval_id": "a", "tool_name": "valve", "tool_version": "1",
        "args_json": "{}", "args_hash": HASH, "permission_level": 3, "tainted": 0, "status": "running",
        "exit_code": None, "result_json": "{}", "error": None, "started_at": NOW, "finished_at": None,
    },
    "documents": {
        "id": "d", "user_id": "u", "project_id": "pr", "path": "/home/notes.txt", "title": None, "mime_type": None,
        "size_bytes": 10, "content_sha256": HASH, "status": "indexed", "error": None, "file_modified_at": None,
        "created_at": NOW, "indexed_at": NOW,
    },
    "document_chunks": {
        "id": "dc", "document_id": "d", "idx": 0, "text": "roses need sun", "token_count": 3, "char_start": 0,
        "char_end": 14, "page": None, "section": None, "metadata_json": "{}",
    },
    "memories": {
        "id": "me", "user_id": "u", "project_id": "pr", "content": "likes roses", "category": "preference",
        "origin": "user_stated", "status": "active", "confidence": 1.0, "importance": 3, "user_confirmed": 1,
        "superseded_by": None, "created_at": NOW, "updated_at": NOW, "last_accessed_at": None, "access_count": 0,
        "expires_at": None,
    },
    "memory_sources": {
        "id": "ms", "memory_id": "me", "conversation_id": "c", "message_id": "m", "document_id": "d",
        "chunk_id": "dc", "source_label": "Tea", "quote": None, "created_at": NOW,
    },
    "chunk_embeddings": {"chunk_id": "dc", "embedder": "mini", "dim": 384, "created_at": NOW},
    "memory_embeddings": {"memory_id": "me", "embedder": "mini", "dim": 384, "created_at": NOW},
    "security_events": {
        "id": 1, "ts": NOW, "user_id": "u", "category": "auth", "severity": "info", "actor": "backend",
        "action": "start", "subject": None, "details_json": "{}", "prev_hash": "0" * 64, "event_hash": "1" * 64,
    },
}  # fmt: skip

# Changes to the valid row that break one CHECK rule each.
BROKEN: dict[str, list[dict[str, Any]]] = {
    "app_settings": [{"value_json": "{"}],
    "user_permissions": [{"max_level": 0}, {"max_level": 5}, {"mode": "sometimes"}],
    "model_configs": [
        {"runtime": "other"}, {"sha256": "abc"}, {"context_length": 0}, {"capabilities_json": "{"}, {"is_cloud": 2},
        {"runtime": "cloud"}, {"is_cloud": 1, "disclosure_ack_at": NOW},
        {"runtime": "cloud", "is_cloud": 1, "disclosure_ack_at": None},
    ],
    "tasks": [
        {"status": "done"}, {"plan_json": "{"}, {"working_state_json": "{"}, {"verification_status": "maybe"},
        {"status": "succeeded"}, {"status": "succeeded", "verification_status": "failed"},
    ],
    "messages": [{"seq": -1}, {"role": "robot"}, {"token_count": -1}, {"state": "half"}],
    "task_steps": [
        {"idx": -1}, {"args_json": "{"}, {"permission_level": 0}, {"permission_level": 5}, {"status": "done"},
        {"attempt_count": -1}, {"verification_json": "{"},
    ],
    "approvals": [
        {"operation_hash": "abc"}, {"effective_level": 0}, {"effective_level": 5}, {"preview_json": "{"},
        {"tainted": 2}, {"status": "maybe"}, {"status": "approved"}, {"status": "denied"},
        {"status": "consumed", "consumed_at": NOW}, {"status": "consumed", "decided_at": NOW},
    ],
    "tool_executions": [
        {"args_json": "{"}, {"args_hash": "abc"}, {"permission_level": 0}, {"permission_level": 5}, {"tainted": 2},
        {"status": "done"}, {"result_json": "{"}, {"approval_id": None},
        {"approval_id": None, "permission_level": 2, "tainted": 1},
    ],
    "memories": [
        {"category": "gossip"}, {"origin": "guess"}, {"status": "maybe"}, {"confidence": -0.1}, {"confidence": 1.1},
        {"importance": 0}, {"importance": 6}, {"user_confirmed": 2}, {"access_count": -1},
        {"origin": "model_inferred", "confidence": 0.69, "user_confirmed": 0},
    ],
    "documents": [{"size_bytes": -1}, {"content_sha256": "abc"}, {"status": "done"}],
    "document_chunks": [
        {"idx": -1}, {"token_count": -1}, {"char_start": -1}, {"metadata_json": "{"}, {"char_start": 5, "char_end": 4},
    ],
    "chunk_embeddings": [{"dim": 0}],
    "memory_embeddings": [{"dim": 0}],
    "security_events": [
        {"severity": "loud"}, {"details_json": "{"}, {"prev_hash": "abc"}, {"event_hash": "abc"},
    ],
}  # fmt: skip


def insert(db: sqlite3.Connection, table: str, how: str = "INSERT", **changes: Any) -> None:
    row = {**ROWS[table], **changes}
    marks = ", ".join("?" * len(row))
    db.execute(f"{how} INTO {table} ({', '.join(row)}) VALUES ({marks})", list(row.values()))


@pytest.fixture
def empty() -> sqlite3.Connection:
    connection = connect(":memory:")
    apply_migrations(connection)
    return connection


@pytest.fixture
def db(empty: sqlite3.Connection) -> sqlite3.Connection:
    """One valid row in every table."""
    for table in ROWS:
        insert(empty, table)
    return empty


def prepared_for(db: sqlite3.Connection, table: str) -> sqlite3.Connection:
    """The database with the row of ``table`` (and whatever hangs on it) taken out again, so a changed one can go in."""
    if table == "security_events":  # rows of the audit log cannot be taken out: start over without it
        fresh = connect(":memory:")
        apply_migrations(fresh)
        return fresh
    db.execute("DELETE FROM tool_executions")  # it restricts the deletion of its approval
    db.execute(f"DELETE FROM {table}")  # noqa: S608 - a table name from ROWS
    for name in ROWS:
        if name != table and not db.execute(f"SELECT 1 FROM {name}").fetchone():  # noqa: S608
            try:
                insert(db, name)
            except sqlite3.IntegrityError:  # hangs on the row that was taken out
                continue
    return db


def schema() -> sqlite3.Connection:
    connection = connect(":memory:")
    apply_migrations(connection)
    return connection


SCHEMA = schema()
TABLES = [
    name
    for (_schema, name, kind, *_rest) in SCHEMA.execute("PRAGMA table_list")
    if kind == "table" and not name.startswith("sqlite_") and name != "schema_migrations"
]
COLUMNS = {table: list(SCHEMA.execute(f"PRAGMA table_info({table})")) for table in ROWS}
FOREIGN_KEYS = [
    (table, column, parent, on_delete)
    for table in ROWS
    for (_id, _seq, parent, column, _to, _update, on_delete, _match) in SCHEMA.execute(
        f"PRAGMA foreign_key_list({table})"
    )
]


# ------------------------------------------------------------------------------------------------ nothing is left out
def test_there_is_a_valid_row_here_for_every_table_and_every_column() -> None:
    assert set(ROWS) == set(TABLES)
    for table, columns in COLUMNS.items():
        assert list(ROWS[table]) == [name for (_cid, name, *_rest) in columns], table


def test_every_check_rule_of_the_schema_has_a_case_here() -> None:
    for table in ROWS:
        (text,) = SCHEMA.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
        rules = len(re.findall(r"\bCHECK\s*\(", text))
        assert len(BROKEN.get(table, [])) >= rules, f"{table} has {rules} CHECK rules and fewer cases"


def test_every_table_is_strict_about_types(empty: sqlite3.Connection) -> None:
    lax = [
        name
        for (_s, name, kind, _n, _w, strict) in empty.execute("PRAGMA table_list")
        if kind == "table" and not strict
    ]
    assert [name for name in lax if not name.startswith("sqlite_")] == []


def test_a_valid_row_goes_into_every_table(db: sqlite3.Connection) -> None:
    for table in ROWS:
        assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (1,), table  # noqa: S608


# ------------------------------------------------------------------------------------------------ the rules
@pytest.mark.parametrize(
    ("table", "changes"),
    [(table, changes) for table, cases in BROKEN.items() for changes in cases],
    ids=lambda value: value if isinstance(value, str) else ",".join(f"{k}={v}" for k, v in value.items()),
)
def test_a_row_that_breaks_a_rule_is_refused(db: sqlite3.Connection, table: str, changes: dict[str, Any]) -> None:
    db = prepared_for(db, table)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        insert(db, table, **changes)


REQUIRED = [
    (table, name)
    for table, columns in COLUMNS.items()
    for (_cid, name, kind, notnull, default, key) in columns
    if (notnull or key) and not (key and kind == "INTEGER")
]


@pytest.mark.parametrize(("table", "column"), REQUIRED)
def test_a_required_column_cannot_be_empty(db: sqlite3.Connection, table: str, column: str) -> None:
    db = prepared_for(db, table)
    with pytest.raises(sqlite3.IntegrityError, match="NOT NULL constraint failed"):
        insert(db, table, **{column: None})


NUMBERS = [
    (table, name) for table, columns in COLUMNS.items() for (_c, name, kind, *_rest) in columns if kind != "TEXT"
]


@pytest.mark.parametrize(("table", "column"), NUMBERS)
def test_a_number_column_takes_no_text(db: sqlite3.Connection, table: str, column: str) -> None:
    db = prepared_for(db, table)
    with pytest.raises(sqlite3.IntegrityError):
        insert(db, table, **{column: "not a number"})


# ------------------------------------------------------------------------------------------------ relations
@pytest.mark.parametrize(("table", "column", "parent", "on_delete"), FOREIGN_KEYS)
def test_a_reference_must_lead_somewhere(
    db: sqlite3.Connection, table: str, column: str, parent: str, on_delete: str
) -> None:
    db = prepared_for(db, table)
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY constraint failed"):
        insert(db, table, **{column: "nobody"})


@pytest.mark.parametrize(("table", "column", "parent", "on_delete"), FOREIGN_KEYS)
def test_deleting_a_parent_does_what_the_schema_says(
    db: sqlite3.Connection, table: str, column: str, parent: str, on_delete: str
) -> None:
    if table == "memories" and parent == "memories":
        insert(db, "memories", id="newer", content="likes tulips")
        db.execute("UPDATE memories SET superseded_by = 'newer' WHERE id = 'me'")
        parent_id = "newer"
    else:
        parent_id = ROWS[parent]["id"]
    if on_delete == "RESTRICT":
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY constraint failed"):
            db.execute(f"DELETE FROM {parent} WHERE id = ?", (parent_id,))  # noqa: S608
        return
    if parent == "approvals":  # pragma: no cover - only the RESTRICT above refers to it today
        raise AssertionError("an approval must not disappear from under an execution")
    db.execute(f"DELETE FROM {parent} WHERE id = ?", (parent_id,))  # noqa: S608
    left = db.execute(f"SELECT {column} FROM {table}").fetchall()  # noqa: S608
    assert left == [] if on_delete == "CASCADE" else left in ([], [(None,)]), f"{table}.{column} still names the parent"


def test_deleting_a_user_takes_everything_of_theirs_and_leaves_the_audit_log(db: sqlite3.Connection) -> None:
    db.execute("DELETE FROM users")
    left = {table for table in ROWS if db.execute(f"SELECT 1 FROM {table}").fetchone()}  # noqa: S608
    # The approval outlives its task on purpose (what was approved stays on record); models belong to the machine.
    assert left == {"model_configs", "approvals", "security_events"}


@pytest.mark.parametrize(
    ("table", "changes"),
    [
        ("users", {"id": "u2"}),
        ("app_settings", {"id": 2}),
        ("projects", {"id": "pr2"}),
        ("messages", {"id": "m2"}),
        ("task_steps", {"id": "s2"}),
        ("documents", {"id": "d2"}),
        ("document_chunks", {"id": "dc2"}),
        ("chunk_embeddings", {}),
        ("memory_embeddings", {}),
    ],
)
def test_what_must_be_unique_is(db: sqlite3.Connection, table: str, changes: dict[str, Any]) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE constraint failed"):
        insert(db, table, **changes)


def test_a_setting_of_the_whole_system_is_unique_too(db: sqlite3.Connection) -> None:
    insert(db, "app_settings", id=2, user_id=None)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE constraint failed"):
        insert(db, "app_settings", id=3, user_id=None)


# ------------------------------------------------------------------------------------------------ search
SEARCHABLE = [
    ("messages", "messages_fts", "content", "garden"),
    ("memories", "memories_fts", "content", "roses"),
    ("document_chunks", "chunks_fts", "text", "roses"),
]


def found(db: sqlite3.Connection, index: str, word: str) -> int:
    return int(db.execute(f"SELECT count(*) FROM {index} WHERE {index} MATCH ?", (word,)).fetchone()[0])  # noqa: S608


def assert_index_matches_its_table(db: sqlite3.Connection, index: str) -> None:
    db.execute(f"INSERT INTO {index} ({index}, rank) VALUES ('integrity-check', 1)")  # noqa: S608


@pytest.mark.parametrize(("table", "index", "column", "word"), SEARCHABLE)
def test_the_search_index_follows_every_way_a_text_can_change(
    db: sqlite3.Connection, table: str, index: str, column: str, word: str
) -> None:
    assert found(db, index, word) == 1
    db.execute(f"UPDATE {table} SET {column} = 'about tulips'")  # noqa: S608
    assert (found(db, index, word), found(db, index, "tulips")) == (0, 1)
    insert(db, table, "INSERT OR REPLACE", **{column: "about daisies"})
    assert (found(db, index, "tulips"), found(db, index, "daisies")) == (0, 1), "the replaced text must be gone"
    assert_index_matches_its_table(db, index)
    db.execute(f"DELETE FROM {table}")  # noqa: S608
    assert found(db, index, "daisies") == 0
    assert_index_matches_its_table(db, index)


def test_search_ignores_accents_and_capitals(db: sqlite3.Connection) -> None:
    db.execute("UPDATE messages SET content = 'Caf\u00e9 Cr\u00e8me'")
    assert found(db, "messages_fts", "cafe") == 1 and found(db, "messages_fts", "CREME") == 1


def test_compacting_the_database_does_not_mix_up_the_search_results(tmp_path: Path) -> None:
    """The indexes find rows by number, and SQLite may number rows anew when it compacts a file."""
    db = connect(tmp_path / "pai.sqlite3")
    try:
        apply_migrations(db)
        for table in ("users", "projects", "model_configs", "conversations", "tasks"):
            insert(db, table)
        for number, word in enumerate(["alpha", "bravo", "charlie", "delta"]):
            insert(db, "messages", id=f"m{number}", seq=number, content=word)
        db.execute("DELETE FROM messages WHERE id IN ('m0', 'm1')")
        db.execute("VACUUM")
        rows = db.execute(
            "SELECT m.id FROM messages_fts f JOIN messages m ON m.rowid = f.rowid WHERE messages_fts MATCH 'charlie'"
        ).fetchall()
        assert rows == [("m2",)]
        assert_index_matches_its_table(db, "messages_fts")
    finally:
        db.close()


# ------------------------------------------------------------------------------------------------ the audit log
@pytest.fixture(params=["the application's connection", "any other connection"])
def audit(request: pytest.FixtureRequest) -> sqlite3.Connection:
    """The log must hold whoever opens the file, so it is also tried without the settings ``connect`` makes."""
    db = connect(":memory:") if request.param.startswith("the") else sqlite3.connect(":memory:", isolation_level=None)
    apply_migrations(db)
    insert(db, "security_events")
    return db


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE security_events SET actor = 'attacker'",
        "UPDATE OR REPLACE security_events SET actor = 'attacker'",
        "DELETE FROM security_events",
        "DELETE FROM security_events WHERE id = 1",
    ],
)
def test_an_event_cannot_be_changed_or_removed(audit: sqlite3.Connection, statement: str) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        audit.execute(statement)
    assert audit.execute("SELECT actor FROM security_events").fetchall() == [("backend",)]


@pytest.mark.parametrize("how", ["INSERT OR REPLACE", "REPLACE", "INSERT OR IGNORE", "INSERT"])
@pytest.mark.parametrize("same", [{"event_hash": "2" * 64}, {"id": 2}], ids=["the-same-number", "the-same-hash"])
def test_an_event_cannot_be_replaced_by_a_new_one(audit: sqlite3.Connection, how: str, same: dict[str, Any]) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        insert(audit, "security_events", how, actor="attacker", **same)
    assert audit.execute("SELECT actor FROM security_events").fetchall() == [("backend",)]


def test_new_events_are_still_taken_in_order(audit: sqlite3.Connection) -> None:
    for number in (2, 3):
        insert(audit, "security_events", id=None, event_hash=str(number) * 64, prev_hash=str(number - 1) * 64)
    assert audit.execute("SELECT id FROM security_events ORDER BY id").fetchall() == [(1,), (2,), (3,)]


@pytest.mark.parametrize("number", [-1, 0, -5])
def test_no_event_can_be_given_a_number_that_would_block_the_log(audit: sqlite3.Connection, number: int) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="ids start at 1"):
        insert(audit, "security_events", id=number, event_hash="7" * 64)
    insert(audit, "security_events", id=None, event_hash="8" * 64)


# ------------------------------------------------------------------------------------------------ the migration files
def test_the_migrations_are_numbered_files_that_say_what_they_are() -> None:
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    assert files
    for path in files:
        assert path.read_text(encoding="utf-8").startswith(f"-- {path.stem}"), path.name

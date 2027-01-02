"""Phase 4 tests: M4.1 history, M4.2 budget/500-msg summary, M4.4 docs, M4.5 hybrid retrieval, M4.6 secret gate."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from backend.core.ids import new_id
from backend.database import migrate
from backend.memory.budget import build_context_window, split_budget
from backend.memory.conversations import Conversations
from backend.memory.documents import DocumentIndexer
from backend.memory.facts import MemoryRefused, MemoryStore
from backend.memory.history import ConversationHistory
from backend.memory.retrieval import HybridRetriever, InMemoryVectorStore


def _make_db(tmp_path: Path) -> tuple[Path, str]:
    db = tmp_path / "pai.sqlite3"
    conn = migrate.connect(db)
    migrate.apply_migrations(conn)
    user_id = new_id()
    conn.execute(
        "INSERT INTO users (id, username, display_name, created_at) VALUES (?, 'alice', 'Alice', 1000)",
        (user_id,),
    )
    conn.commit()
    conn.close()
    return db, user_id


def test_m41_history_search_archive_export_and_delete_clears_fts(tmp_path: Path) -> None:
    db, _ = _make_db(tmp_path)
    convs = Conversations(db)
    history = ConversationHistory(db)

    conv, _ = convs.ask(None, "Notes about quantum cryptography milestones")
    convs.ask(conv.id, "Remember lattice keys")

    hits = history.search("quantum")
    assert len(hits) == 1
    assert hits[0].conversation_id == conv.id

    assert history.set_archived(conv.id, archived=True, now_ms=2000) is True
    assert history.search("quantum") == []
    assert len(history.search("quantum", include_archived=True)) == 1

    exported = history.export(conv.id)
    assert exported is not None and len(exported["messages"]) == 2

    assert history.delete(conv.id) is True
    assert history.search("quantum", include_archived=True) == []
    # Double-check the raw FTS index itself has zero rows left.
    conn = migrate.connect(db)
    fts_rows = conn.execute("SELECT COUNT(*) FROM messages_fts").fetchone()[0]
    conn.close()
    assert fts_rows == 0


def test_m42_budget_split_and_500_message_conversation() -> None:
    split = split_budget(1000)
    assert (split.recent_tokens, split.summary_tokens, split.memories_tokens, split.documents_tokens) == (
        400,
        100,
        200,
        250,
    )
    assert split.reserve_tokens == 50

    messages = [f"Message {i}: discussing project architecture and privacy guarantees." for i in range(500)]
    window = build_context_window(
        total_tokens=1000,
        messages=messages,
        memories=["Prefers concise summaries."] * 10,
        documents=["Excerpt about encrypted storage."] * 10,
    )
    assert window.used_tokens <= 1000
    assert window.summary != ""
    assert window.recent_messages[-1] == messages[-1]


def _make_docx(path: Path, text: str) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>',
        )


def _make_xlsx(path: Path, text: str) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/sharedStrings.xml", f"<sst><si><t>{text}</t></si></sst>")


def test_m44_document_sync_handles_formats_and_corrupt_files(tmp_path: Path) -> None:
    db, user_id = _make_db(tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "plan.md").write_text("Business plan for local AI assistant. " * 120, encoding="utf-8")
    _make_docx(docs / "notes.docx", "Quarterly revenue review and privacy checklist.")
    _make_xlsx(docs / "budget.xlsx", "Annual server budget is zero dollars.")
    (docs / "broken.docx").write_bytes(b"not a zip file")

    indexer = DocumentIndexer(db)
    report1 = indexer.sync_folders(user_id, [docs])
    assert report1.indexed == 3
    assert report1.failed == 1
    assert report1.removed == 0

    # Unchanged run skips re-indexing.
    report2 = indexer.sync_folders(user_id, [docs])
    assert report2.indexed == 0
    assert report2.unchanged == 3

    # Modify one and delete one.
    (docs / "notes.docx").unlink()
    (docs / "budget.xlsx").write_bytes((docs / "budget.xlsx").read_bytes())
    _make_xlsx(docs / "budget.xlsx", "Updated zero cloud budget.")
    report3 = indexer.sync_folders(user_id, [docs])
    assert report3.indexed == 1
    assert report3.removed == 1


def test_m45_hybrid_retrieval_cites_dedupes_and_marks_untrusted(tmp_path: Path) -> None:
    db, user_id = _make_db(tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "strategy.txt").write_text(
        "Our business plan prioritizes local encryption and zero cloud.", encoding="utf-8"
    )
    (docs / "duplicate.txt").write_text(
        "Our business plan prioritizes local encryption and zero cloud.", encoding="utf-8"
    )
    (docs / "other.txt").write_text("Recipes for sourdough bread and cinnamon rolls.", encoding="utf-8")

    indexer = DocumentIndexer(db)
    indexer.sync_folders(user_id, [docs])

    vectors = InMemoryVectorStore()
    conn = migrate.connect(db)
    chunk_rows = conn.execute("SELECT id, text FROM document_chunks").fetchall()
    conn.close()
    for cid, text in chunk_rows:
        vec = [1.0, 0.0] if "encryption" in str(text) else [0.0, 1.0]
        vectors.upsert(str(cid), vec)

    retriever = HybridRetriever(db, vector_store=vectors, duplicate_threshold=0.85)
    hits = retriever.search_documents(
        user_id=user_id,
        query="business plan encryption",
        query_vector=[1.0, 0.0],
        limit=5,
    )
    assert len(hits) == 1  # duplicate dropped
    assert hits[0].citation.page == 1
    assert hits[0].citation.title in {"strategy.txt", "duplicate.txt"}
    tagged = hits[0].as_tagged_text()
    assert tagged.source == "untrusted"
    assert "doc:" in tagged.label


@pytest.mark.parametrize(
    "secret_text",
    [
        "My password is supersecretvalue123",
        "Use passphrase: correct horse battery staple",
        "OpenAI key sk-1234567890abcdefghijklmnop",
        "GitHub token ghp_1234567890abcdefghij12345",
        "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
        "My PIN: 4829",
    ],
)
def test_m46_secret_gate_blocks_passwords_and_keys(tmp_path: Path, secret_text: str) -> None:
    db, user_id = _make_db(tmp_path)
    store = MemoryStore(db)
    with pytest.raises(MemoryRefused) as exc:
        store.add(user_id=user_id, content=secret_text, category="fact")
    assert exc.value.reason == "secret-detected"
    assert store.list_memories(user_id=user_id) == []


def test_m46_pause_categories_pending_supersede_expiry_and_delete(tmp_path: Path) -> None:
    db, user_id = _make_db(tmp_path)
    now = [10_000]
    store = MemoryStore(db, clock=lambda: now[0])

    # Pause blocks writes
    store.update_settings(paused=True, disabled_categories=["interest"], user_id=user_id)
    with pytest.raises(MemoryRefused) as exc:
        store.add(user_id=user_id, content="Likes hiking", category="preference")
    assert exc.value.reason == "paused"

    # Resume, but disabled category stays blocked
    store.update_settings(paused=False, disabled_categories=["interest"], user_id=user_id)
    with pytest.raises(MemoryRefused) as exc:
        store.add(user_id=user_id, content="Follows astronomy", category="interest")
    assert exc.value.reason == "category-disabled"

    # Uncertain inferred fact waits in pending_review
    guess = store.add(
        user_id=user_id,
        content="Probably prefers dark mode",
        category="preference",
        origin="model_inferred",
        confidence=0.4,
    )
    assert guess.status == "pending_review"
    assert store.confirm(guess.id, accept=True).status == "active"

    # Duplicate refused
    with pytest.raises(MemoryRefused) as exc:
        store.add(user_id=user_id, content="probably prefers dark mode", category="preference")
    assert exc.value.reason == "duplicate"

    # Superseding preserves old row without deleting history
    newer = store.add(
        user_id=user_id,
        content="Prefers light mode during daytime",
        category="preference",
        supersedes_id=guess.id,
        expires_at=now[0] + 5000,
    )
    active = store.list_memories(user_id=user_id)
    assert [m.id for m in active] == [newer.id]
    assert len(store.export(user_id=user_id)) == 2

    # Expiry hides expired memory
    now[0] += 6000
    assert store.list_memories(user_id=user_id) == []

    # Delete removes completely (including FTS index)
    assert store.delete(newer.id) is True
    assert store.list_memories(user_id=user_id, query="daytime", include_expired=True) == []

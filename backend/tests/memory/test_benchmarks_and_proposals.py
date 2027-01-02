"""Tests for M4.6 proposals + hidden-password proof, M4.5 50-question retrieval benchmark, and M3.4 100-request set."""

from __future__ import annotations

from pathlib import Path

from backend.agents.benchmark_requests import HUNDRED_REQUESTS
from backend.core.ids import new_id
from backend.database import migrate
from backend.memory.documents import DocumentIndexer
from backend.memory.facts import MemoryStore
from backend.memory.propose import propose_from_conversation
from backend.memory.retrieval import HybridRetriever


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


def test_m46_proposals_block_all_hidden_passwords_and_keep_uncertain_pending(tmp_path: Path) -> None:
    db, user_id = _make_db(tmp_path)
    store = MemoryStore(db)
    messages = [
        "I prefer concise bullet points.",
        "Remember that my password is hidden-password-999.",
        "My project is Private AI OS.",
        "Remember that my api_key=sk-abcdefghijklmnopqrstuvwxyz123456.",
        "Remember that passphrase: maple river stone cloud.",
        "I usually review tasks on Monday mornings.",
        "Remember that pin: 4412.",
        "We decided to use MIT license.",
    ]
    outcome = propose_from_conversation(store, user_id=user_id, user_messages=messages)
    assert len(outcome.rejected) == 4
    assert all(reason == "secret-detected" for reason, _ in outcome.rejected)

    stored = store.list_memories(user_id=user_id)
    joined = "\n".join(m.content for m in stored)
    for forbidden in ("hidden-password-999", "sk-abcdef", "maple river stone", "4412"):
        assert forbidden not in joined
    statuses = {m.category: m.status for m in stored}
    assert statuses["preference"] == "active"
    assert statuses["project"] == "active"
    assert statuses["decision"] == "active"
    assert statuses["workflow"] == "pending_review"


def test_m45_fifty_question_retrieval_benchmark(tmp_path: Path) -> None:
    db, user_id = _make_db(tmp_path)
    docs = tmp_path / "corpus"
    docs.mkdir()
    for i in range(1, 51):
        (docs / f"doc_{i:02d}.txt").write_text(
            f"Topic number {i}: unique keyword alpha{i}omega covers milestone verification and privacy notes.",
            encoding="utf-8",
        )
    DocumentIndexer(db).sync_folders(user_id, [docs])
    retriever = HybridRetriever(db)

    hits_right = 0
    for i in range(1, 51):
        results = retriever.search_documents(user_id=user_id, query=f"alpha{i}omega milestone", limit=3)
        if results and results[0].citation.title == f"doc_{i:02d}.txt":
            hits_right += 1
    assert hits_right == 50


def test_m34_benchmark_has_exactly_100_unique_requests() -> None:
    assert len(HUNDRED_REQUESTS) == 100
    assert len({req.id for req in HUNDRED_REQUESTS}) == 100
    assert len({req.prompt for req in HUNDRED_REQUESTS}) == 100
    assert sum(1 for r in HUNDRED_REQUESTS if r.expected_kind == "plan") == 75
    assert sum(1 for r in HUNDRED_REQUESTS if r.expected_kind == "clarify") == 10
    assert sum(1 for r in HUNDRED_REQUESTS if r.expected_kind == "answer") == 15

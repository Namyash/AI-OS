"""Conversation history search, archive, delete, and export (M4.1)."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.database import migrate

_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)


def _fts_query(raw: str) -> str:
    """Turn arbitrary user input into a safe FTS5 AND-query of quoted tokens."""
    tokens = _TOKEN_RE.findall(raw)
    if not tokens:
        return ""
    return " AND ".join(f'"{tok}"' for tok in tokens[:16])


@dataclass(frozen=True, slots=True)
class ConversationMatch:
    conversation_id: str
    title: str
    snippet: str
    message_id: str
    created_at: int
    archived: bool


class ConversationHistory:
    """Extends persisted conversations with FTS5 search, archive, delete, and export."""

    def __init__(self, database: Path) -> None:
        self._database = database

    def _connect(self) -> sqlite3.Connection:
        return migrate.connect(self._database)

    def search(self, query: str, *, include_archived: bool = False, limit: int = 50) -> list[ConversationMatch]:
        fts = _fts_query(query)
        if not fts:
            return []
        conn = self._connect()
        try:
            sql = """
                SELECT c.id, c.title, m.content, m.id, m.created_at, c.archived_at
                FROM messages_fts
                JOIN messages m ON m.rowid = messages_fts.rowid
                JOIN conversations c ON c.id = m.conversation_id
                WHERE messages_fts MATCH ?
            """
            params: list[Any] = [fts]
            if not include_archived:
                sql += " AND c.archived_at IS NULL"
            sql += " ORDER BY bm25(messages_fts), m.created_at DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [
                ConversationMatch(
                    conversation_id=str(r[0]),
                    title=str(r[1] or "Conversation"),
                    snippet=str(r[2])[:240],
                    message_id=str(r[3]),
                    created_at=int(r[4]),
                    archived=r[5] is not None,
                )
                for r in rows
            ]
        finally:
            conn.close()

    def set_archived(self, conversation_id: str, *, archived: bool, now_ms: int) -> bool:
        conn = self._connect()
        try:
            cursor = conn.execute(
                "UPDATE conversations SET archived_at = ?, updated_at = ? WHERE id = ?",
                (now_ms if archived else None, now_ms, conversation_id),
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def delete(self, conversation_id: str) -> bool:
        """Delete a conversation and all messages (triggers remove them from ``messages_fts``)."""
        conn = self._connect()
        try:
            cursor = conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def export(self, conversation_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            crow = conn.execute(
                "SELECT id, title, summary, created_at, updated_at, archived_at FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()
            if crow is None:
                return None
            mrows = conn.execute(
                """
                SELECT id, seq, role, content, model_name, created_at
                FROM messages WHERE conversation_id = ? ORDER BY seq ASC
                """,
                (conversation_id,),
            ).fetchall()
            return {
                "id": str(crow[0]),
                "title": crow[1],
                "summary": crow[2],
                "created_at": int(crow[3]),
                "updated_at": int(crow[4]),
                "archived_at": None if crow[5] is None else int(crow[5]),
                "messages": [
                    {
                        "id": str(m[0]),
                        "seq": int(m[1]),
                        "role": str(m[2]),
                        "content": str(m[3]),
                        "model_name": None if m[4] is None else str(m[4]),
                        "created_at": int(m[5]),
                    }
                    for m in mrows
                ],
            }
        finally:
            conn.close()

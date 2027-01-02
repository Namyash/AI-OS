"""Personal facts & memory store with secret gate, categories, superseding, and expiry (M4.6)."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from backend.core.ids import new_id
from backend.database import migrate

MemoryCategory = Literal[
    "preference", "project", "interest", "decision", "instruction", "workflow", "knowledge", "fact"
]
MemoryOrigin = Literal["user_stated", "model_inferred", "user_edited"]
MemoryStatus = Literal["active", "pending_review", "rejected"]

SETTINGS_KEY = "memory_settings"

# Deterministic secret detector: refuses passwords, passphrases, tokens, private keys, and API keys.
_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\b(?:password|passphrase|api[_ -]?key|secret|token|pin)\s*(?:is|=|:)\s*\S{3,}"),
)
_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def contains_secret(text: str) -> bool:
    return any(pattern.search(text) for pattern in _SECRET_PATTERNS)


def _normalize(text: str) -> str:
    return " ".join(text.lower().split())


@dataclass(frozen=True, slots=True)
class MemorySettings:
    paused: bool = False
    disabled_categories: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MemoryItem:
    id: str
    user_id: str
    project_id: str | None
    content: str
    category: str
    origin: str
    status: str
    confidence: float
    importance: int
    user_confirmed: bool
    superseded_by: str | None
    created_at: int
    updated_at: int
    expires_at: int | None


class MemoryRefused(Exception):
    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


class MemoryStore:
    """Manages long-term user memories with deterministic gating and FTS5 search."""

    def __init__(self, database: Path, *, clock: Callable[[], int] = _now_ms) -> None:
        self._database = database
        self._clock = clock

    def _connect(self) -> sqlite3.Connection:
        return migrate.connect(self._database)

    # ------------------------------------------------------------------ settings
    def settings(self, user_id: str | None = None) -> MemorySettings:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE COALESCE(user_id, '') = COALESCE(?, '') AND key = ?",
                (user_id, SETTINGS_KEY),
            ).fetchone()
            if row is None:
                return MemorySettings()
            data = json.loads(str(row[0]))
            return MemorySettings(
                paused=bool(data.get("paused", False)),
                disabled_categories=tuple(str(c) for c in data.get("disabled_categories", ())),
            )
        finally:
            conn.close()

    def update_settings(
        self,
        *,
        paused: bool,
        disabled_categories: list[str],
        user_id: str | None = None,
    ) -> MemorySettings:
        now = self._clock()
        payload = json.dumps(
            {"paused": bool(paused), "disabled_categories": sorted(set(disabled_categories))},
            sort_keys=True,
            separators=(",", ":"),
        )
        conn = self._connect()
        try:
            existing = conn.execute(
                "SELECT id FROM app_settings WHERE COALESCE(user_id, '') = COALESCE(?, '') AND key = ?",
                (user_id, SETTINGS_KEY),
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO app_settings (user_id, key, value_json, updated_at) VALUES (?, ?, ?, ?)",
                    (user_id, SETTINGS_KEY, payload, now),
                )
            else:
                conn.execute(
                    "UPDATE app_settings SET value_json = ?, updated_at = ? WHERE id = ?",
                    (payload, now, int(existing[0])),
                )
            conn.commit()
            return MemorySettings(paused=bool(paused), disabled_categories=tuple(sorted(set(disabled_categories))))
        finally:
            conn.close()

    # ------------------------------------------------------------------ write / gate
    def add(
        self,
        *,
        user_id: str,
        content: str,
        category: MemoryCategory,
        origin: MemoryOrigin = "user_stated",
        confidence: float = 1.0,
        importance: int = 3,
        user_confirmed: bool = False,
        project_id: str | None = None,
        expires_at: int | None = None,
        supersedes_id: str | None = None,
    ) -> MemoryItem:
        cleaned = content.strip()
        if not cleaned:
            raise MemoryRefused("empty", "Memory content cannot be empty.")
        if contains_secret(cleaned):
            raise MemoryRefused("secret-detected", "Passwords, keys and tokens are never stored in memory.")

        cfg = self.settings(user_id)
        if cfg.paused:
            raise MemoryRefused("paused", "Memory recording is paused.")
        if category in cfg.disabled_categories:
            raise MemoryRefused("category-disabled", f"Category '{category}' is switched off.")

        # Uncertain model assumptions wait for explicit user confirmation.
        status: MemoryStatus = "active"
        if origin == "model_inferred" and confidence < 0.7 and not user_confirmed:
            status = "pending_review"

        now = self._clock()
        memory_id = new_id()
        norm = _normalize(cleaned)
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT id, content FROM memories WHERE user_id = ? AND superseded_by IS NULL AND status != 'rejected'",
                (user_id,),
            ).fetchall()
            for row in existing:
                if _normalize(str(row[1])) == norm and str(row[0]) != supersedes_id:
                    raise MemoryRefused("duplicate", "That memory is already stored.")

            conn.execute(
                """
                INSERT INTO memories
                    (id, user_id, project_id, content, category, origin, status,
                     confidence, importance, user_confirmed, created_at, updated_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    memory_id,
                    user_id,
                    project_id,
                    cleaned,
                    category,
                    origin,
                    status,
                    float(confidence),
                    int(importance),
                    1 if user_confirmed else 0,
                    now,
                    now,
                    expires_at,
                ),
            )
            if supersedes_id is not None:
                conn.execute(
                    "UPDATE memories SET superseded_by = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                    (memory_id, now, supersedes_id, user_id),
                )
            conn.commit()
            return self._get_on(conn, memory_id)
        except MemoryRefused:
            conn.rollback()
            raise
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def confirm(self, memory_id: str, *, accept: bool) -> MemoryItem | None:
        now = self._clock()
        conn = self._connect()
        try:
            new_status = "active" if accept else "rejected"
            conn.execute(
                "UPDATE memories SET status = ?, user_confirmed = ?, updated_at = ? WHERE id = ?",
                (new_status, 1 if accept else 0, now, memory_id),
            )
            conn.commit()
            return self._get_optional_on(conn, memory_id)
        finally:
            conn.close()

    def edit(self, memory_id: str, content: str) -> MemoryItem | None:
        cleaned = content.strip()
        if not cleaned:
            raise MemoryRefused("empty", "Memory content cannot be empty.")
        if contains_secret(cleaned):
            raise MemoryRefused("secret-detected", "Passwords, keys and tokens are never stored in memory.")
        now = self._clock()
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE memories SET content = ?, origin = 'user_edited', user_confirmed = 1, "
                "status = 'active', updated_at = ? WHERE id = ?",
                (cleaned, now, memory_id),
            )
            conn.commit()
            return self._get_optional_on(conn, memory_id)
        finally:
            conn.close()

    def delete(self, memory_id: str) -> bool:
        conn = self._connect()
        try:
            cursor = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    # ------------------------------------------------------------------ query & export
    def list_memories(
        self,
        *,
        user_id: str | None = None,
        query: str = "",
        include_superseded: bool = False,
        include_expired: bool = False,
        limit: int = 100,
    ) -> list[MemoryItem]:
        now = self._clock()
        conn = self._connect()
        try:
            params: list[Any] = []
            tokens = _TOKEN_RE.findall(query)
            if tokens:
                fts = " AND ".join(f'"{t}"' for t in tokens[:16])
                sql = (
                    "SELECT m.id, m.user_id, m.project_id, m.content, m.category, m.origin, m.status,"
                    " m.confidence, m.importance, m.user_confirmed, m.superseded_by,"
                    " m.created_at, m.updated_at, m.expires_at"
                    " FROM memories_fts JOIN memories m ON m.rowid = memories_fts.rowid"
                    " WHERE memories_fts MATCH ?"
                )
                params.append(fts)
            else:
                sql = (
                    "SELECT m.id, m.user_id, m.project_id, m.content, m.category, m.origin, m.status,"
                    " m.confidence, m.importance, m.user_confirmed, m.superseded_by,"
                    " m.created_at, m.updated_at, m.expires_at"
                    " FROM memories m WHERE 1 = 1"
                )
            if user_id is not None:
                sql += " AND m.user_id = ?"
                params.append(user_id)
            if not include_superseded:
                sql += " AND m.superseded_by IS NULL"
            if not include_expired:
                sql += " AND (m.expires_at IS NULL OR m.expires_at > ?)"
                params.append(now)
            sql += " ORDER BY m.importance DESC, m.updated_at DESC LIMIT ?"
            params.append(limit)
            return [self._row_to_item(r) for r in conn.execute(sql, tuple(params)).fetchall()]
        finally:
            conn.close()

    def export(self, *, user_id: str | None = None) -> list[dict[str, Any]]:
        items = self.list_memories(user_id=user_id, include_superseded=True, include_expired=True, limit=10_000)
        return [
            {
                "id": item.id,
                "category": item.category,
                "content": item.content,
                "origin": item.origin,
                "status": item.status,
                "confidence": item.confidence,
                "importance": item.importance,
                "user_confirmed": item.user_confirmed,
                "superseded_by": item.superseded_by,
                "created_at": item.created_at,
                "updated_at": item.updated_at,
                "expires_at": item.expires_at,
            }
            for item in items
        ]

    def _row_to_item(self, r: tuple[Any, ...]) -> MemoryItem:
        return MemoryItem(
            id=str(r[0]),
            user_id=str(r[1]),
            project_id=None if r[2] is None else str(r[2]),
            content=str(r[3]),
            category=str(r[4]),
            origin=str(r[5]),
            status=str(r[6]),
            confidence=float(r[7]),
            importance=int(r[8]),
            user_confirmed=bool(r[9]),
            superseded_by=None if r[10] is None else str(r[10]),
            created_at=int(r[11]),
            updated_at=int(r[12]),
            expires_at=None if r[13] is None else int(r[13]),
        )

    def _get_optional_on(self, conn: sqlite3.Connection, memory_id: str) -> MemoryItem | None:
        row = conn.execute(
            """
            SELECT id, user_id, project_id, content, category, origin, status,
                   confidence, importance, user_confirmed, superseded_by, created_at, updated_at, expires_at
            FROM memories WHERE id = ?
            """,
            (memory_id,),
        ).fetchone()
        return None if row is None else self._row_to_item(row)

    def _get_on(self, conn: sqlite3.Connection, memory_id: str) -> MemoryItem:
        item = self._get_optional_on(conn, memory_id)
        if item is None:
            raise LookupError(f"Unknown memory: {memory_id}")
        return item

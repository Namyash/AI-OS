"""Append-only, SHA-256 hash-chained audit log backed by ``security_events`` (M3.2)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from backend.database import migrate

GENESIS_HASH = "0" * 64
Severity = Literal["info", "notice", "warning", "critical"]


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _canonical_event_body(
    *,
    ts: int,
    user_id: str | None,
    category: str,
    severity: str,
    actor: str,
    action: str,
    subject: str | None,
    details_json: str,
) -> str:
    return json.dumps(
        {
            "ts": ts,
            "user_id": user_id,
            "category": category,
            "severity": severity,
            "actor": actor,
            "action": action,
            "subject": subject,
            "details": json.loads(details_json),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def compute_event_hash(
    prev_hash: str,
    *,
    ts: int,
    user_id: str | None,
    category: str,
    severity: str,
    actor: str,
    action: str,
    subject: str | None,
    details_json: str,
) -> str:
    body = _canonical_event_body(
        ts=ts,
        user_id=user_id,
        category=category,
        severity=severity,
        actor=actor,
        action=action,
        subject=subject,
        details_json=details_json,
    )
    return hashlib.sha256(f"{prev_hash}{body}".encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class AuditRecord:
    id: int
    ts: int
    prev_hash: str
    event_hash: str


@dataclass(frozen=True, slots=True)
class ChainVerification:
    ok: bool
    count: int
    broken_id: int | None = None
    reason: str = ""


class AuditLog:
    """Writes and verifies hash-chained entries in ``security_events``."""

    def __init__(self, database: Path, *, clock: Callable[[], int] = _now_ms) -> None:
        self._database = database
        self._clock = clock

    def record(
        self,
        *,
        category: str,
        severity: Severity,
        actor: str,
        action: str,
        subject: str | None = None,
        user_id: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> AuditRecord:
        ts = self._clock()
        details_json = json.dumps(dict(details or {}), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        conn = migrate.connect(self._database)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT event_hash FROM security_events ORDER BY id DESC LIMIT 1").fetchone()
            prev_hash = str(row[0]) if row is not None else GENESIS_HASH
            event_hash = compute_event_hash(
                prev_hash,
                ts=ts,
                user_id=user_id,
                category=category,
                severity=severity,
                actor=actor,
                action=action,
                subject=subject,
                details_json=details_json,
            )
            cursor = conn.execute(
                """
                INSERT INTO security_events
                    (ts, user_id, category, severity, actor, action, subject, details_json, prev_hash, event_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, user_id, category, severity, actor, action, subject, details_json, prev_hash, event_hash),
            )
            conn.commit()
            return AuditRecord(id=int(cursor.lastrowid or 0), ts=ts, prev_hash=prev_hash, event_hash=event_hash)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def verify_chain(self) -> ChainVerification:
        conn = migrate.connect(self._database)
        try:
            return verify_chain_on(conn)
        finally:
            conn.close()


def verify_chain_on(conn: sqlite3.Connection) -> ChainVerification:
    """Walk every row in ``security_events`` from id 1 and confirm the SHA-256 chain is intact."""
    expected_prev = GENESIS_HASH
    count = 0
    rows = conn.execute(
        """
        SELECT id, ts, user_id, category, severity, actor, action, subject, details_json, prev_hash, event_hash
        FROM security_events
        ORDER BY id ASC
        """
    )
    for row in rows:
        count += 1
        row_id = int(row[0])
        prev_hash = str(row[9])
        event_hash = str(row[10])
        if prev_hash != expected_prev:
            return ChainVerification(ok=False, count=count, broken_id=row_id, reason="prev_hash mismatch")
        computed = compute_event_hash(
            prev_hash,
            ts=int(row[1]),
            user_id=None if row[2] is None else str(row[2]),
            category=str(row[3]),
            severity=str(row[4]),
            actor=str(row[5]),
            action=str(row[6]),
            subject=None if row[7] is None else str(row[7]),
            details_json=str(row[8]),
        )
        if computed != event_hash:
            return ChainVerification(ok=False, count=count, broken_id=row_id, reason="event_hash mismatch")
        expected_prev = event_hash
    return ChainVerification(ok=True, count=count)

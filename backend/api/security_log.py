"""HTTP routes for the hash-chained security audit log and permission rules (M5.5)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from backend.api.helper_calls import no_store
from backend.core.errors import DatabaseUnavailable, NotFound
from backend.database import migrate
from backend.security.audit import verify_chain_on


class SecurityEventReply(BaseModel):
    id: int
    ts: int
    user_id: str | None
    category: str
    severity: str
    actor: str
    action: str
    subject: str | None
    details: dict[str, Any]
    prev_hash: str
    event_hash: str


class ChainStatusReply(BaseModel):
    ok: bool
    count: int
    broken_id: int | None
    reason: str


class SecurityEventsReply(BaseModel):
    chain: ChainStatusReply
    events: list[SecurityEventReply]


class PermissionRuleReply(BaseModel):
    id: str
    user_id: str
    capability: str
    scope: str
    max_level: int
    mode: str
    created_at: int
    expires_at: int | None


class PermissionListReply(BaseModel):
    rules: list[PermissionRuleReply]


def _read_events(database: Path, limit: int) -> tuple[ChainStatusReply, list[SecurityEventReply]]:
    conn = migrate.connect(database)
    try:
        chain = verify_chain_on(conn)
        rows = conn.execute(
            """
            SELECT id, ts, user_id, category, severity, actor, action, subject, details_json, prev_hash, event_hash
            FROM security_events
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        events = [
            SecurityEventReply(
                id=int(r[0]),
                ts=int(r[1]),
                user_id=None if r[2] is None else str(r[2]),
                category=str(r[3]),
                severity=str(r[4]),
                actor=str(r[5]),
                action=str(r[6]),
                subject=None if r[7] is None else str(r[7]),
                details=json.loads(str(r[8])),
                prev_hash=str(r[9]),
                event_hash=str(r[10]),
            )
            for r in rows
        ]
        return (
            ChainStatusReply(ok=chain.ok, count=chain.count, broken_id=chain.broken_id, reason=chain.reason),
            events,
        )
    finally:
        conn.close()


def security_log_router(database: Path) -> APIRouter:
    router = APIRouter(prefix="/v1/security", dependencies=[Depends(no_store)])

    @router.get("/events", response_model=SecurityEventsReply)
    def list_events(limit: int = Query(default=100, ge=1, le=500)) -> SecurityEventsReply:
        try:
            chain, events = _read_events(database, limit)
            return SecurityEventsReply(chain=chain, events=events)
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.get("/events/export")
    def export_events() -> dict[str, Any]:
        try:
            chain, events = _read_events(database, 10_000)
            return {
                "chain": chain.model_dump(),
                "events": [event.model_dump() for event in reversed(events)],
            }
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.get("/permissions", response_model=PermissionListReply)
    def list_permissions() -> PermissionListReply:
        conn = migrate.connect(database)
        try:
            rows = conn.execute(
                """
                SELECT id, user_id, capability, scope, max_level, mode, created_at, expires_at
                FROM user_permissions
                ORDER BY created_at DESC
                """
            ).fetchall()
            return PermissionListReply(
                rules=[
                    PermissionRuleReply(
                        id=str(r[0]),
                        user_id=str(r[1]),
                        capability=str(r[2]),
                        scope=str(r[3]),
                        max_level=int(r[4]),
                        mode=str(r[5]),
                        created_at=int(r[6]),
                        expires_at=None if r[7] is None else int(r[7]),
                    )
                    for r in rows
                ]
            )
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc
        finally:
            conn.close()

    @router.delete("/permissions/{rule_id}")
    def revoke_permission(rule_id: str) -> dict[str, bool]:
        conn = migrate.connect(database)
        try:
            cur = conn.execute("DELETE FROM user_permissions WHERE id = ?", (rule_id,))
            conn.commit()
            if cur.rowcount == 0:
                raise NotFound
            return {"revoked": True}
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc
        finally:
            conn.close()

    return router

"""Deterministic permission guard, scoped rules, and single-use approvals (M3.2).

MUST NOT import ``backend.llm``, ``backend.agents``, or ``model_runtime`` (enforced by tests/security/test_layering.py).
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from backend.core.ids import new_id
from backend.database import migrate
from backend.security.audit import AuditLog

DEFAULT_APPROVAL_TTL_MS = 10 * 60 * 1000  # 10 minutes

PermissionMode = Literal["allow", "ask", "deny"]
ApprovalStatus = Literal["pending", "approved", "denied", "expired", "consumed"]
DecisionKind = Literal["allow", "ask", "deny"]


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def effective_level(declared_level: int, floor_level: int = 1) -> int:
    """Permission levels can only go up, never down, clamped to 1..4."""
    if not (1 <= declared_level <= 4) or not (1 <= floor_level <= 4):
        raise ValueError("Permission level must be between 1 and 4.")
    return max(declared_level, floor_level)


def _scope_matches(rule_scope: str, target_scope: str) -> bool:
    if rule_scope == "*":
        return True
    if target_scope == rule_scope:
        return True
    prefix = rule_scope.rstrip("/\\")
    if not prefix:
        return False
    return target_scope.startswith(prefix + "/") or target_scope.startswith(prefix + "\\")


class ApprovalError(Exception):
    """An approval could not be granted or consumed."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True, slots=True)
class PermissionRule:
    id: str
    user_id: str
    capability: str
    scope: str
    max_level: int
    mode: PermissionMode
    created_at: int
    expires_at: int | None


@dataclass(frozen=True, slots=True)
class Approval:
    id: str
    task_id: str | None
    step_id: str | None
    tool_name: str
    operation_hash: str
    effective_level: int
    preview_json: str
    tainted: bool
    status: ApprovalStatus
    requested_at: int
    expires_at: int
    decided_at: int | None
    consumed_at: int | None


@dataclass(frozen=True, slots=True)
class Decision:
    kind: DecisionKind
    effective_level: int
    tainted: bool
    requires_approval: bool
    typed_confirmation_required: bool
    reason: str
    taint_sources: tuple[str, ...] = ()


class PermissionStore:
    """Reads and manages scoped capability rules in ``user_permissions``."""

    def __init__(self, database: Path, *, clock: Callable[[], int] = _now_ms) -> None:
        self._database = database
        self._clock = clock

    def grant(
        self,
        *,
        user_id: str,
        capability: str,
        scope: str,
        max_level: int,
        mode: PermissionMode,
        expires_at: int | None = None,
    ) -> PermissionRule:
        if not (1 <= max_level <= 4):
            raise ValueError("max_level must be between 1 and 4")
        rule_id = new_id()
        now = self._clock()
        conn = migrate.connect(self._database)
        try:
            conn.execute(
                """
                INSERT INTO user_permissions (id, user_id, capability, scope, max_level, mode, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (rule_id, user_id, capability, scope, max_level, mode, now, expires_at),
            )
            conn.commit()
            return PermissionRule(
                id=rule_id,
                user_id=user_id,
                capability=capability,
                scope=scope,
                max_level=max_level,
                mode=mode,
                created_at=now,
                expires_at=expires_at,
            )
        finally:
            conn.close()

    def active_rules(self, user_id: str, capability: str) -> list[PermissionRule]:
        now = self._clock()
        conn = migrate.connect(self._database)
        try:
            rows = conn.execute(
                """
                SELECT id, user_id, capability, scope, max_level, mode, created_at, expires_at
                FROM user_permissions
                WHERE user_id = ? AND capability = ? AND (expires_at IS NULL OR expires_at > ?)
                """,
                (user_id, capability, now),
            ).fetchall()
            return [
                PermissionRule(
                    id=str(row[0]),
                    user_id=str(row[1]),
                    capability=str(row[2]),
                    scope=str(row[3]),
                    max_level=int(row[4]),
                    mode=row[5],
                    created_at=int(row[6]),
                    expires_at=None if row[7] is None else int(row[7]),
                )
                for row in rows
            ]
        finally:
            conn.close()


class ApprovalStore:
    """Single-use, expiring approvals bound to ``operation_hash``."""

    def __init__(
        self,
        database: Path,
        *,
        clock: Callable[[], int] = _now_ms,
        ttl_ms: int = DEFAULT_APPROVAL_TTL_MS,
    ) -> None:
        self._database = database
        self._clock = clock
        self._ttl_ms = ttl_ms

    def request(
        self,
        *,
        tool_name: str,
        operation_hash: str,
        level: int,
        preview: Mapping[str, Any],
        tainted: bool,
        task_id: str | None = None,
        step_id: str | None = None,
    ) -> Approval:
        now = self._clock()
        approval_id = new_id()
        expires_at = now + self._ttl_ms
        preview_json = json.dumps(dict(preview), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        conn = migrate.connect(self._database)
        try:
            conn.execute(
                """
                INSERT INTO approvals
                    (id, task_id, step_id, tool_name, operation_hash, effective_level,
                     preview_json, tainted, status, requested_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    approval_id,
                    task_id,
                    step_id,
                    tool_name,
                    operation_hash,
                    level,
                    preview_json,
                    1 if tainted else 0,
                    now,
                    expires_at,
                ),
            )
            conn.commit()
            return Approval(
                id=approval_id,
                task_id=task_id,
                step_id=step_id,
                tool_name=tool_name,
                operation_hash=operation_hash,
                effective_level=level,
                preview_json=preview_json,
                tainted=tainted,
                status="pending",
                requested_at=now,
                expires_at=expires_at,
                decided_at=None,
                consumed_at=None,
            )
        finally:
            conn.close()

    def decide(self, approval_id: str, *, approve: bool) -> Approval:
        now = self._clock()
        conn = migrate.connect(self._database)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status, expires_at FROM approvals WHERE id = ?",
                (approval_id,),
            ).fetchone()
            if row is None:
                raise ApprovalError("not-found", "That approval request does not exist.")
            status, expires_at = str(row[0]), int(row[1])
            if status != "pending":
                raise ApprovalError("already-decided", f"Approval is already {status}.")
            if now >= expires_at:
                conn.execute("UPDATE approvals SET status = 'expired' WHERE id = ?", (approval_id,))
                conn.commit()
                raise ApprovalError("expired", "That approval request has expired.")
            new_status: ApprovalStatus = "approved" if approve else "denied"
            conn.execute(
                "UPDATE approvals SET status = ?, decided_at = ? WHERE id = ?",
                (new_status, now, approval_id),
            )
            conn.commit()
            return self._get_on(conn, approval_id)
        except ApprovalError:
            raise
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def consume(
        self,
        approval_id: str,
        *,
        tool_name: str,
        operation_hash: str,
        level: int,
    ) -> Approval:
        """Atomically consume a matching, approved, non-expired approval exactly once."""
        now = self._clock()
        conn = migrate.connect(self._database)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT tool_name, operation_hash, effective_level, status, expires_at FROM approvals WHERE id = ?",
                (approval_id,),
            ).fetchone()
            if row is None:
                raise ApprovalError("not-found", "Approval not found.")
            r_tool, r_hash, r_level, status, expires_at = (
                str(row[0]),
                str(row[1]),
                int(row[2]),
                str(row[3]),
                int(row[4]),
            )
            if status == "pending":
                raise ApprovalError("not-approved", "Approval has not been granted yet.")
            if status != "approved":
                raise ApprovalError("invalid-status", f"Approval cannot be used (status: {status}).")
            if now >= expires_at:
                conn.execute("UPDATE approvals SET status = 'expired' WHERE id = ?", (approval_id,))
                conn.commit()
                raise ApprovalError("expired", "Approval has expired.")
            if r_tool != tool_name or r_hash != operation_hash:
                raise ApprovalError("hash-mismatch", "Approval does not match this exact operation.")
            if r_level < level:
                raise ApprovalError("level-mismatch", "Approval does not cover this permission level.")
            conn.execute(
                "UPDATE approvals SET status = 'consumed', consumed_at = ? WHERE id = ? AND status = 'approved'",
                (now, approval_id),
            )
            conn.commit()
            return self._get_on(conn, approval_id)
        except ApprovalError:
            raise
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _get_on(self, conn: sqlite3.Connection, approval_id: str) -> Approval:
        row = conn.execute(
            """
            SELECT id, task_id, step_id, tool_name, operation_hash, effective_level,
                   preview_json, tainted, status, requested_at, expires_at, decided_at, consumed_at
            FROM approvals
            WHERE id = ?
            """,
            (approval_id,),
        ).fetchone()
        if row is None:
            raise ApprovalError("not-found", "Approval not found.")
        return Approval(
            id=str(row[0]),
            task_id=None if row[1] is None else str(row[1]),
            step_id=None if row[2] is None else str(row[2]),
            tool_name=str(row[3]),
            operation_hash=str(row[4]),
            effective_level=int(row[5]),
            preview_json=str(row[6]),
            tainted=bool(row[7]),
            status=row[8],
            requested_at=int(row[9]),
            expires_at=int(row[10]),
            decided_at=None if row[11] is None else int(row[11]),
            consumed_at=None if row[12] is None else int(row[12]),
        )


_MODE_PRECEDENCE: dict[PermissionMode, int] = {"deny": 3, "ask": 2, "allow": 1}


class Guard:
    """Authorizes every tool call deterministically and independently of the AI."""

    def __init__(
        self,
        database: Path,
        *,
        clock: Callable[[], int] = _now_ms,
        approval_ttl_ms: int = DEFAULT_APPROVAL_TTL_MS,
    ) -> None:
        self._database = database
        self._clock = clock
        self.permissions = PermissionStore(database, clock=clock)
        self.approvals = ApprovalStore(database, clock=clock, ttl_ms=approval_ttl_ms)
        self.audit = AuditLog(database, clock=clock)

    def evaluate(
        self,
        *,
        user_id: str,
        capability: str,
        scope: str,
        declared_level: int,
        floor_level: int = 1,
        tainted: bool = False,
        taint_sources: tuple[str, ...] = (),
    ) -> Decision:
        level = effective_level(declared_level, floor_level)
        rules = [r for r in self.permissions.active_rules(user_id, capability) if _scope_matches(r.scope, scope)]

        # Explicit deny always wins regardless of level or taint.
        if any(r.mode == "deny" for r in rules):
            return Decision(
                kind="deny",
                effective_level=level,
                tainted=tainted,
                requires_approval=False,
                typed_confirmation_required=False,
                reason="Denied by a permission rule.",
                taint_sources=taint_sources,
            )

        # Level 4: never auto-allowed; always asks with typed confirmation.
        if level == 4:
            return Decision(
                kind="ask",
                effective_level=level,
                tainted=tainted,
                requires_approval=True,
                typed_confirmation_required=True,
                reason="Critical actions always require approval and typed confirmation.",
                taint_sources=taint_sources,
            )

        # Level 3: never auto-allowed.
        if level == 3:
            return Decision(
                kind="ask",
                effective_level=level,
                tainted=tainted,
                requires_approval=True,
                typed_confirmation_required=False,
                reason="Sensitive actions always require approval.",
                taint_sources=taint_sources,
            )

        # Tainted turn: any level >= 2 always requires explicit approval.
        if tainted and level >= 2:
            return Decision(
                kind="ask",
                effective_level=level,
                tainted=True,
                requires_approval=True,
                typed_confirmation_required=False,
                reason="Untrusted content influenced this turn; approval is required before making changes.",
                taint_sources=taint_sources,
            )

        # Choose the most specific matching scope; break ties with deny > ask > allow.
        covering = [r for r in rules if r.max_level >= level]
        if not covering:
            return Decision(
                kind="ask",
                effective_level=level,
                tainted=tainted,
                requires_approval=True,
                typed_confirmation_required=False,
                reason="No matching permission rule allows this action automatically.",
                taint_sources=taint_sources,
            )
        best_len = max(len(r.scope) if r.scope != "*" else 0 for r in covering)
        tied = [r for r in covering if (len(r.scope) if r.scope != "*" else 0) == best_len]
        chosen = max(tied, key=lambda r: _MODE_PRECEDENCE[r.mode])
        if chosen.mode == "allow":
            return Decision(
                kind="allow",
                effective_level=level,
                tainted=tainted,
                requires_approval=False,
                typed_confirmation_required=False,
                reason="Allowed by an active permission rule.",
                taint_sources=taint_sources,
            )
        return Decision(
            kind="ask",
            effective_level=level,
            tainted=tainted,
            requires_approval=True,
            typed_confirmation_required=False,
            reason="Configured to ask before running.",
            taint_sources=taint_sources,
        )

    def authorize_execution(
        self,
        *,
        user_id: str,
        capability: str,
        scope: str,
        tool_name: str,
        operation_hash: str,
        declared_level: int,
        floor_level: int = 1,
        tainted: bool = False,
        taint_sources: tuple[str, ...] = (),
        approval_id: str | None = None,
    ) -> tuple[Decision, Approval | None]:
        """Authorize and (if needed) atomically consume a single-use approval. Logs to the audit chain."""
        decision = self.evaluate(
            user_id=user_id,
            capability=capability,
            scope=scope,
            declared_level=declared_level,
            floor_level=floor_level,
            tainted=tainted,
            taint_sources=taint_sources,
        )
        if decision.kind == "deny":
            self.audit.record(
                category="permission",
                severity="notice",
                actor="guard",
                action="deny",
                subject=tool_name,
                user_id=user_id,
                details={"level": decision.effective_level, "scope": scope, "tainted": tainted},
            )
            raise ApprovalError("denied", decision.reason)

        consumed: Approval | None = None
        if decision.requires_approval:
            if approval_id is None:
                self.audit.record(
                    category="permission",
                    severity="notice",
                    actor="guard",
                    action="approval_missing",
                    subject=tool_name,
                    user_id=user_id,
                    details={"level": decision.effective_level, "scope": scope, "tainted": tainted},
                )
                raise ApprovalError("approval-required", decision.reason)
            consumed = self.approvals.consume(
                approval_id,
                tool_name=tool_name,
                operation_hash=operation_hash,
                level=decision.effective_level,
            )

        self.audit.record(
            category="permission",
            severity="info" if decision.effective_level < 3 else "notice",
            actor="guard",
            action="allow",
            subject=tool_name,
            user_id=user_id,
            details={
                "level": decision.effective_level,
                "scope": scope,
                "tainted": tainted,
                "approval_id": None if consumed is None else consumed.id,
            },
        )
        return decision, consumed

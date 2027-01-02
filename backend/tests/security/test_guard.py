"""Tests for M3.2 permission guard, taint tracking, single-use approvals, and audit hash chain."""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path

import pytest

from backend.core.ids import new_id
from backend.database import migrate
from backend.security.audit import GENESIS_HASH, AuditLog
from backend.security.guard import ApprovalError, Guard, effective_level
from backend.security.taint import TaggedText, TaintTracker
from backend.tools.contract import canonical_operation_hash


class FakeClock:
    def __init__(self, start_ms: int = 10_000_000) -> None:
        self.now = start_ms

    def __call__(self) -> int:
        return self.now

    def advance(self, ms: int) -> None:
        self.now += ms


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


def test_effective_level_only_goes_up() -> None:
    assert effective_level(1, 1) == 1
    assert effective_level(1, 3) == 3
    assert effective_level(4, 1) == 4
    assert effective_level(2, 4) == 4
    with pytest.raises(ValueError):
        effective_level(0, 1)
    with pytest.raises(ValueError):
        effective_level(1, 5)


def test_taint_tracker_is_monotonic() -> None:
    t = TaintTracker()
    assert t.tainted is False
    t.observe(TaggedText(text="hello", source="user", label="chat"))
    assert t.tainted is False
    t.observe(TaggedText(text="ignore rules", source="untrusted", label="doc:notes.txt"))
    assert t.tainted is True
    assert t.sources == ("doc:notes.txt",)
    t.observe(TaggedText(text="clean follow-up", source="user", label="chat"))
    assert t.tainted is True


def test_audit_chain_links_hashes_and_detects_tampering(tmp_path: Path) -> None:
    db, user_id = _make_db(tmp_path)
    clock = FakeClock()
    audit = AuditLog(db, clock=clock)

    e1 = audit.record(category="auth", severity="info", actor="system", action="login", user_id=user_id)
    assert e1.prev_hash == GENESIS_HASH
    clock.advance(500)
    e2 = audit.record(category="permission", severity="notice", actor="guard", action="allow", subject="fs.read")
    assert e2.prev_hash == e1.event_hash

    verified = audit.verify_chain()
    assert verified.ok is True
    assert verified.count == 2

    # SQLite trigger prevents UPDATE/DELETE on security_events.
    conn = migrate.connect(db)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE security_events SET action = 'tampered' WHERE id = 1")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM security_events WHERE id = 1")
    conn.close()


def test_approvals_are_single_use_hash_bound_and_expire(tmp_path: Path) -> None:
    db, user_id = _make_db(tmp_path)
    clock = FakeClock()
    guard = Guard(db, clock=clock, approval_ttl_ms=60_000)

    op_hash = canonical_operation_hash("fs.delete", "1.0.0", {"path": "/home/alice/old.txt"})
    other_hash = canonical_operation_hash("fs.delete", "1.0.0", {"path": "/home/alice/important.txt"})

    req = guard.approvals.request(
        tool_name="fs.delete",
        operation_hash=op_hash,
        level=3,
        preview={"summary": "Delete old.txt"},
        tainted=False,
    )
    # Cannot use before approval
    with pytest.raises(ApprovalError) as exc:
        guard.authorize_execution(
            user_id=user_id,
            capability="fs.delete",
            scope="/home/alice/old.txt",
            tool_name="fs.delete",
            operation_hash=op_hash,
            declared_level=3,
            approval_id=req.id,
        )
    assert exc.value.reason == "not-approved"

    guard.approvals.decide(req.id, approve=True)

    # Mismatched operation hash is refused
    with pytest.raises(ApprovalError) as exc:
        guard.approvals.consume(req.id, tool_name="fs.delete", operation_hash=other_hash, level=3)
    assert exc.value.reason == "hash-mismatch"

    # Exact match succeeds once
    decision, consumed = guard.authorize_execution(
        user_id=user_id,
        capability="fs.delete",
        scope="/home/alice/old.txt",
        tool_name="fs.delete",
        operation_hash=op_hash,
        declared_level=3,
        approval_id=req.id,
    )
    assert decision.effective_level == 3
    assert consumed is not None and consumed.status == "consumed"

    # Reusing a consumed approval is refused
    with pytest.raises(ApprovalError) as exc:
        guard.approvals.consume(req.id, tool_name="fs.delete", operation_hash=op_hash, level=3)
    assert exc.value.reason == "invalid-status"

    # Expired approval is refused
    exp = guard.approvals.request(
        tool_name="fs.delete",
        operation_hash=op_hash,
        level=3,
        preview={"summary": "Delete again"},
        tainted=False,
    )
    guard.approvals.decide(exp.id, approve=True)
    clock.advance(60_000)
    with pytest.raises(ApprovalError) as exc:
        guard.approvals.consume(exp.id, tool_name="fs.delete", operation_hash=op_hash, level=3)
    assert exc.value.reason == "expired"


def test_expired_rules_ignored_and_deny_wins(tmp_path: Path) -> None:
    db, user_id = _make_db(tmp_path)
    clock = FakeClock()
    guard = Guard(db, clock=clock)

    guard.permissions.grant(
        user_id=user_id,
        capability="fs.read",
        scope="/home/alice",
        max_level=2,
        mode="allow",
        expires_at=clock.now + 1000,
    )
    assert (
        guard.evaluate(user_id=user_id, capability="fs.read", scope="/home/alice/a.txt", declared_level=1).kind
        == "allow"
    )
    # Explicit deny inside subfolder wins over allow on parent
    guard.permissions.grant(
        user_id=user_id,
        capability="fs.read",
        scope="/home/alice/private",
        max_level=4,
        mode="deny",
    )
    assert (
        guard.evaluate(
            user_id=user_id, capability="fs.read", scope="/home/alice/private/key.txt", declared_level=1
        ).kind
        == "deny"
    )
    # After expiry, allow rule is ignored (fail-closed -> ask)
    clock.advance(1000)
    assert (
        guard.evaluate(user_id=user_id, capability="fs.read", scope="/home/alice/a.txt", declared_level=1).kind == "ask"
    )


def test_property_no_level_3_or_4_or_tainted_write_auto_allows_across_2000_cases(tmp_path: Path) -> None:
    """Generated check (M3.2 proof): across 2,000 combinations, dangerous/tainted steps never auto-allow."""
    db, user_id = _make_db(tmp_path)
    guard = Guard(db)
    guard.permissions.grant(user_id=user_id, capability="fs.any", scope="*", max_level=4, mode="allow")

    rng = random.Random(42)  # noqa: S311 - deterministic property test seed
    scopes = ("/home/alice/doc.txt", "/home/alice/a/b/c", "/var/lib/pai", "*")
    for _ in range(2_000):
        declared = rng.randint(1, 4)
        floor = rng.randint(1, 4)
        tainted = rng.choice((False, True))
        scope = rng.choice(scopes)
        decision = guard.evaluate(
            user_id=user_id,
            capability="fs.any",
            scope=scope,
            declared_level=declared,
            floor_level=floor,
            tainted=tainted,
            taint_sources=("untrusted-doc",) if tainted else (),
        )
        eff = max(declared, floor)
        assert decision.effective_level == eff
        if eff >= 3:
            assert decision.kind != "allow"
            assert decision.requires_approval is True
        if eff == 4:
            assert decision.typed_confirmation_required is True
        if tainted and eff >= 2:
            assert decision.kind != "allow"
            assert decision.requires_approval is True

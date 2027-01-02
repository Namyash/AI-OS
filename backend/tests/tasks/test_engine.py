"""Tests for M3.3 resumable task engine: verification, approvals, recovery, timeouts, cancellation, retries."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import cast

import pytest
from pydantic import Field

from backend.core.ids import new_id
from backend.database import migrate
from backend.security.guard import Guard
from backend.tasks.engine import PlannedStep, TaskEngine
from backend.tools.contract import (
    PermissionLevel,
    Preview,
    Tool,
    ToolContext,
    ToolInput,
    ToolOutput,
    Verification,
)
from backend.tools.files_read import file_read_tools
from backend.tools.files_write import UndoLog, file_write_tools
from backend.tools.registry import ToolRegistry


def _setup(tmp_path: Path, *, step_timeout_s: float = 5.0):
    db = tmp_path / "pai.sqlite3"
    root = tmp_path / "workspace"
    root.mkdir()
    conn = migrate.connect(db)
    migrate.apply_migrations(conn)
    user_id = new_id()
    conn.execute(
        "INSERT INTO users (id, username, display_name, created_at) VALUES (?, 'alice', 'Alice', 1000)",
        (user_id,),
    )
    conn.commit()
    conn.close()

    undo = UndoLog()
    registry = ToolRegistry()
    for tool in (*file_read_tools(), *file_write_tools(undo)):
        registry.register(tool)
    guard = Guard(db)
    ctx = ToolContext(allowed_roots=(root,))
    engine = TaskEngine(db, registry, guard, ctx, step_timeout_s=step_timeout_s, max_idempotent_retries=2)
    return db, root, user_id, registry, guard, ctx, engine, undo


def test_task_runs_verifies_and_chains_audit(tmp_path: Path) -> None:
    _, root, user_id, _, guard, _, engine, _ = _setup(tmp_path)
    guard.permissions.grant(user_id=user_id, capability="fs.write", scope=str(root), max_level=2, mode="allow")

    task = engine.create_task(
        user_id=user_id,
        objective="Create Personal Documents folder",
        steps=[PlannedStep(description="Make folder", tool_name="fs.mkdir", args={"path": "Personal Documents"})],
    )
    outcome = engine.run(task.id)
    assert outcome.task.status == "succeeded"
    assert outcome.task.verification_status == "verified"
    assert (root / "Personal Documents").is_dir()
    assert guard.audit.verify_chain().ok is True


def test_task_pauses_for_approval_then_resumes(tmp_path: Path) -> None:
    _, root, user_id, _, guard, _, engine, _ = _setup(tmp_path)
    target = root / "old.txt"
    target.write_text("stale", encoding="utf-8")

    task = engine.create_task(
        user_id=user_id,
        objective="Trash old file",
        steps=[PlannedStep(description="Move old.txt to trash", tool_name="fs.trash_delete", args={"path": "old.txt"})],
    )
    first = engine.run(task.id)
    assert first.pending_approval is not None
    assert first.task.status == "awaiting_approval"
    assert target.exists()

    guard.approvals.decide(first.pending_approval.approval_id, approve=True)
    second = engine.run(task.id, approvals={first.pending_approval.step_id: first.pending_approval.approval_id})
    assert second.task.status == "succeeded"
    assert not target.exists()


@pytest.mark.parametrize("crash_at", ["task_started", "before_step", "after_step"])
def test_recover_on_boot_handles_crash_at_every_checkpoint(tmp_path: Path, crash_at: str) -> None:
    db, root, user_id, _, guard, _, engine, _ = _setup(tmp_path)
    guard.permissions.grant(user_id=user_id, capability="fs.write", scope=str(root), max_level=2, mode="allow")

    task = engine.create_task(
        user_id=user_id,
        objective="Create two folders",
        steps=[
            PlannedStep(description="Folder A", tool_name="fs.mkdir", args={"path": "A"}),
            PlannedStep(description="Folder B", tool_name="fs.mkdir", args={"path": "B"}),
        ],
    )

    class SimulatedCrash(RuntimeError):
        pass

    def crash(point: str, _ref: str) -> None:
        if point == crash_at:
            raise SimulatedCrash(point)

    with pytest.raises(SimulatedCrash):
        engine.run(task.id, on_checkpoint=crash)

    # Restart simulation: recover_on_boot marks running task interrupted.
    fresh_engine = TaskEngine(db, engine._registry, guard, engine._context)
    recovered = fresh_engine.recover_on_boot()
    assert recovered == [task.id]
    assert fresh_engine.get_task(task.id).status == "interrupted"

    # Resume finishes cleanly (approving step 2 if step 1's output tainted the same run).
    resumed = fresh_engine.run(task.id)
    if resumed.pending_approval is not None:
        assert resumed.task.status == "awaiting_approval"
        guard.approvals.decide(resumed.pending_approval.approval_id, approve=True)
        resumed = fresh_engine.run(
            task.id,
            approvals={resumed.pending_approval.step_id: resumed.pending_approval.approval_id},
        )
    assert resumed.task.status == "succeeded"
    assert (root / "A").is_dir() and (root / "B").is_dir()


def test_abandon_cancels_interrupted_task(tmp_path: Path) -> None:
    _, root, user_id, _, guard, _, engine, _ = _setup(tmp_path)
    guard.permissions.grant(user_id=user_id, capability="fs.write", scope=str(root), max_level=2, mode="allow")
    task = engine.create_task(
        user_id=user_id,
        objective="Make folder",
        steps=[PlannedStep(description="Folder", tool_name="fs.mkdir", args={"path": "X"})],
    )
    abandoned = engine.abandon(task.id)
    assert abandoned.status == "cancelled"
    assert abandoned.steps[0].status == "cancelled"
    assert not (root / "X").exists()


def test_idempotent_retry_and_non_idempotent_no_retry_and_timeout(tmp_path: Path) -> None:
    _, _root, user_id, registry, guard, _, engine, _ = _setup(tmp_path, step_timeout_s=0.15)
    guard.permissions.grant(user_id=user_id, capability="test.cap", scope="*", max_level=1, mode="allow")

    class EmptyIn(ToolInput):
        mode: str = Field(default="flaky")

    class EmptyOut(ToolOutput):
        ok: bool

    attempts: dict[str, int] = {"flaky": 0, "once": 0}

    class FlakyIdempotent(Tool):
        name = "test.flaky"
        version = "1.0.0"
        capability = "test.cap"
        description = "Fails once then succeeds"
        max_level: PermissionLevel = 1
        idempotent = True
        input_model = EmptyIn
        output_model = EmptyOut

        def level(self, args: ToolInput) -> PermissionLevel:
            return 1

        def scope(self, args: ToolInput, ctx: ToolContext) -> str:
            return "*"

        def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
            return Preview(summary="flaky")

        def execute(self, args: ToolInput, ctx: ToolContext) -> EmptyOut:
            mode = cast(EmptyIn, args).mode
            if mode == "slow":
                time.sleep(0.5)
                return EmptyOut(ok=True)
            attempts["flaky"] += 1
            if attempts["flaky"] < 2:
                raise RuntimeError("transient")
            return EmptyOut(ok=True)

        def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
            return Verification(ok=True, detail="ok")

    class NonIdempotentFail(Tool):
        name = "test.once"
        version = "1.0.0"
        capability = "test.cap"
        description = "Fails without retrying"
        max_level: PermissionLevel = 1
        idempotent = False
        input_model = EmptyIn
        output_model = EmptyOut

        def level(self, args: ToolInput) -> PermissionLevel:
            return 1

        def scope(self, args: ToolInput, ctx: ToolContext) -> str:
            return "*"

        def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
            return Preview(summary="once")

        def execute(self, args: ToolInput, ctx: ToolContext) -> EmptyOut:
            attempts["once"] += 1
            raise RuntimeError("boom")

        def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
            return Verification(ok=False, detail="nope")

    registry.register(FlakyIdempotent())
    registry.register(NonIdempotentFail())

    t_ok = engine.create_task(
        user_id=user_id,
        objective="Retry flaky",
        steps=[PlannedStep(description="flaky", tool_name="test.flaky", args={"mode": "flaky"})],
    )
    assert engine.run(t_ok.id).task.status == "succeeded"
    assert attempts["flaky"] == 2

    t_once = engine.create_task(
        user_id=user_id,
        objective="No retry non-idempotent",
        steps=[PlannedStep(description="once", tool_name="test.once", args={})],
    )
    assert engine.run(t_once.id).task.status == "failed"
    assert attempts["once"] == 1

    t_slow = engine.create_task(
        user_id=user_id,
        objective="Timeout slow step",
        steps=[PlannedStep(description="slow", tool_name="test.flaky", args={"mode": "slow"})],
    )
    res = engine.run(t_slow.id)
    assert res.task.status == "failed"
    assert "timed out" in (res.task.error or "")

    # Cancel request during execution
    t_cancel = engine.create_task(
        user_id=user_id,
        objective="Cancel test",
        steps=[PlannedStep(description="A", tool_name="fs.mkdir", args={"path": "C"})],
    )
    ev = threading.Event()
    engine.request_cancel(t_cancel.id)
    assert engine.get_task(t_cancel.id).status == "cancelled"
    assert not ev.is_set()

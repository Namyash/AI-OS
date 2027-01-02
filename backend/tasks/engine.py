"""Resumable, verified task execution engine backed by SQLite (M3.3).

Every task and step transition is persisted before and after execution. Open tasks left ``running`` across a
restart are marked ``interrupted`` so the user can resume or abandon them explicitly.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from backend.core.ids import new_id
from backend.database import migrate
from backend.security.guard import ApprovalError, Guard
from backend.security.taint import TaintTracker
from backend.tools.contract import (
    ToolContext,
    ToolError,
    ToolInput,
    ToolOutput,
    Verification,
    canonical_operation_hash,
)
from backend.tools.registry import ToolRegistry

TaskStatus = Literal[
    "pending",
    "planning",
    "awaiting_approval",
    "running",
    "verifying",
    "succeeded",
    "failed",
    "cancelled",
    "interrupted",
]
StepStatus = Literal["pending", "awaiting_approval", "running", "succeeded", "failed", "skipped", "cancelled"]

DEFAULT_STEP_TIMEOUT_S = 30.0
DEFAULT_MAX_IDEMPOTENT_RETRIES = 2


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _json(data: Mapping[str, Any]) -> str:
    return json.dumps(dict(data), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


@dataclass(frozen=True, slots=True)
class PlannedStep:
    description: str
    tool_name: str
    args: dict[str, Any]


@dataclass(frozen=True, slots=True)
class StepRecord:
    id: str
    task_id: str
    idx: int
    description: str
    tool_name: str
    args: dict[str, Any]
    permission_level: int
    status: StepStatus
    attempt_count: int
    verification: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class TaskRecord:
    id: str
    user_id: str
    objective: str
    status: TaskStatus
    verification_status: Literal["unverified", "verified", "failed"]
    result_summary: str | None
    error: str | None
    steps: tuple[StepRecord, ...]


@dataclass(frozen=True, slots=True)
class PendingApproval:
    step_id: str
    approval_id: str
    tool_name: str
    effective_level: int
    reason: str
    typed_confirmation_required: bool
    preview: dict[str, Any]


@dataclass(frozen=True, slots=True)
class RunOutcome:
    task: TaskRecord
    pending_approval: PendingApproval | None = None
    verified_outputs: tuple[tuple[str, dict[str, Any]], ...] = ()


class TaskEngine:
    """Executes validated tool plans with DB persistence, guard checks, timeouts, cancellation, and recovery."""

    def __init__(
        self,
        database: Path,
        registry: ToolRegistry,
        guard: Guard,
        context: ToolContext,
        *,
        clock: Callable[[], int] = _now_ms,
        step_timeout_s: float = DEFAULT_STEP_TIMEOUT_S,
        max_idempotent_retries: int = DEFAULT_MAX_IDEMPOTENT_RETRIES,
    ) -> None:
        self._database = database
        self._registry = registry
        self._guard = guard
        self._context = context
        self._clock = clock
        self._step_timeout_s = step_timeout_s
        self._max_idempotent_retries = max_idempotent_retries
        self._cancel_events: dict[str, threading.Event] = {}
        self._cancel_lock = threading.Lock()

    # ------------------------------------------------------------------ lifecycle & recovery
    def recover_on_boot(self) -> list[str]:
        """Mark any task left ``running``/``verifying``/``planning`` as ``interrupted``."""
        now = self._clock()
        conn = migrate.connect(self._database)
        try:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT id FROM tasks WHERE status IN ('planning', 'running', 'verifying')"
            ).fetchall()
            task_ids = [str(row[0]) for row in rows]
            if task_ids:
                conn.executemany(
                    "UPDATE tasks SET status = 'interrupted', updated_at = ? WHERE id = ?",
                    [(now, tid) for tid in task_ids],
                )
                conn.executemany(
                    "UPDATE task_steps SET status = 'pending' WHERE status = 'running' AND task_id = ?",
                    [(tid,) for tid in task_ids],
                )
            conn.commit()
            return task_ids
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def create_task(
        self,
        *,
        user_id: str,
        objective: str,
        steps: list[PlannedStep],
        conversation_id: str | None = None,
    ) -> TaskRecord:
        now = self._clock()
        task_id = new_id()
        validated: list[tuple[PlannedStep, int]] = []
        for step in steps:
            tool, parsed_args = self._registry.validate_args(step.tool_name, step.args)
            validated.append((step, tool.level(parsed_args)))

        plan_json = _json(
            {
                "steps": [
                    {"description": s.description, "tool_name": s.tool_name, "args": s.args}
                    for s, _ in validated
                ]
            }
        )
        conn = migrate.connect(self._database)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT INTO tasks
                    (id, user_id, conversation_id, objective, status, plan_json,
                     verification_status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'pending', ?, 'unverified', ?, ?)
                """,
                (task_id, user_id, conversation_id, objective, plan_json, now, now),
            )
            for idx, (step, lvl) in enumerate(validated):
                conn.execute(
                    """
                    INSERT INTO task_steps
                        (id, task_id, idx, description, tool_name, args_json, permission_level, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
                    """,
                    (new_id(), task_id, idx, step.description, step.tool_name, _json(step.args), lvl),
                )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self.get_task(task_id)

    def get_task(self, task_id: str) -> TaskRecord:
        conn = migrate.connect(self._database)
        try:
            trow = conn.execute(
                """
                SELECT id, user_id, objective, status, verification_status, result_summary, error
                FROM tasks WHERE id = ?
                """,
                (task_id,),
            ).fetchone()
            if trow is None:
                raise LookupError(f"Unknown task: {task_id}")
            srows = conn.execute(
                """
                SELECT id, task_id, idx, description, tool_name, args_json, permission_level,
                       status, attempt_count, verification_json
                FROM task_steps WHERE task_id = ? ORDER BY idx ASC
                """,
                (task_id,),
            ).fetchall()
            steps = tuple(
                StepRecord(
                    id=str(r[0]),
                    task_id=str(r[1]),
                    idx=int(r[2]),
                    description=str(r[3]),
                    tool_name=str(r[4]),
                    args=json.loads(str(r[5])),
                    permission_level=int(r[6]),
                    status=r[7],
                    attempt_count=int(r[8]),
                    verification=None if r[9] is None else json.loads(str(r[9])),
                )
                for r in srows
            )
            return TaskRecord(
                id=str(trow[0]),
                user_id=str(trow[1]),
                objective=str(trow[2]),
                status=trow[3],
                verification_status=trow[4],
                result_summary=None if trow[5] is None else str(trow[5]),
                error=None if trow[6] is None else str(trow[6]),
                steps=steps,
            )
        finally:
            conn.close()

    def request_cancel(self, task_id: str) -> None:
        with self._cancel_lock:
            event = self._cancel_events.get(task_id)
            if event is not None:
                event.set()
        now = self._clock()
        conn = migrate.connect(self._database)
        try:
            conn.execute(
                "UPDATE tasks SET status = 'cancelled', finished_at = ?, updated_at = ? "
                "WHERE id = ? AND status IN ('pending', 'awaiting_approval', 'interrupted')",
                (now, now, task_id),
            )
            conn.commit()
        finally:
            conn.close()

    def abandon(self, task_id: str) -> TaskRecord:
        now = self._clock()
        conn = migrate.connect(self._database)
        try:
            conn.execute(
                "UPDATE tasks SET status = 'cancelled', finished_at = ?, updated_at = ? "
                "WHERE id = ? AND status IN ('pending', 'awaiting_approval', 'interrupted')",
                (now, now, task_id),
            )
            conn.execute(
                "UPDATE task_steps SET status = 'cancelled' "
                "WHERE task_id = ? AND status IN ('pending', 'awaiting_approval', 'running')",
                (task_id,),
            )
            conn.commit()
        finally:
            conn.close()
        return self.get_task(task_id)

    # ------------------------------------------------------------------ execution
    def run(
        self,
        task_id: str,
        *,
        taint: TaintTracker | None = None,
        approvals: Mapping[str, str] | None = None,
        on_checkpoint: Callable[[str, str], None] | None = None,
    ) -> RunOutcome:
        """Execute pending steps sequentially with verification, guard checks, timeouts, and cancellation."""
        tracker = taint or TaintTracker()
        approval_map = dict(approvals or {})
        cancel_event = threading.Event()
        with self._cancel_lock:
            self._cancel_events[task_id] = cancel_event

        verified_outputs: list[tuple[str, dict[str, Any]]] = []
        try:
            task = self.get_task(task_id)
            if task.status in {"succeeded", "cancelled", "failed"}:
                return RunOutcome(task=task)

            self._update_task(task_id, status="running", started_if_null=True)
            if on_checkpoint is not None:
                on_checkpoint("task_started", task_id)

            for step in task.steps:
                if step.status == "succeeded":
                    continue
                if cancel_event.is_set():
                    self._mark_cancelled(task_id, step.id)
                    return RunOutcome(task=self.get_task(task_id), verified_outputs=tuple(verified_outputs))

                tool, parsed_args = self._registry.validate_args(step.tool_name, step.args)
                declared_level = tool.level(parsed_args)
                scope = tool.scope(parsed_args, self._context)
                op_hash = canonical_operation_hash(tool.name, tool.version, parsed_args.model_dump(mode="json"))

                decision = self._guard.evaluate(
                    user_id=task.user_id,
                    capability=tool.capability,
                    scope=scope,
                    declared_level=declared_level,
                    tainted=tracker.tainted,
                    taint_sources=tracker.sources,
                )
                if decision.kind == "deny":
                    self._update_step(step.id, status="failed", verification={"ok": False, "detail": decision.reason})
                    self._update_task(
                        task_id,
                        status="failed",
                        verification_status="failed",
                        error=decision.reason,
                        finished=True,
                    )
                    return RunOutcome(task=self.get_task(task_id), verified_outputs=tuple(verified_outputs))

                approval_id = approval_map.get(step.id)
                if decision.requires_approval and approval_id is None:
                    preview = tool.preview(parsed_args, self._context).model_dump(mode="json")
                    req = self._guard.approvals.request(
                        task_id=task_id,
                        step_id=step.id,
                        tool_name=tool.name,
                        operation_hash=op_hash,
                        level=decision.effective_level,
                        preview=preview,
                        tainted=tracker.tainted,
                    )
                    self._update_step(step.id, status="awaiting_approval")
                    self._update_task(task_id, status="awaiting_approval")
                    return RunOutcome(
                        task=self.get_task(task_id),
                        pending_approval=PendingApproval(
                            step_id=step.id,
                            approval_id=req.id,
                            tool_name=tool.name,
                            effective_level=decision.effective_level,
                            reason=decision.reason,
                            typed_confirmation_required=decision.typed_confirmation_required,
                            preview=preview,
                        ),
                        verified_outputs=tuple(verified_outputs),
                    )

                try:
                    decision, consumed = self._guard.authorize_execution(
                        user_id=task.user_id,
                        capability=tool.capability,
                        scope=scope,
                        tool_name=tool.name,
                        operation_hash=op_hash,
                        declared_level=declared_level,
                        tainted=tracker.tainted,
                        taint_sources=tracker.sources,
                        approval_id=approval_id,
                    )
                except ApprovalError as exc:
                    self._update_step(step.id, status="failed", verification={"ok": False, "detail": exc.detail})
                    self._update_task(
                        task_id,
                        status="failed",
                        verification_status="failed",
                        error=exc.detail,
                        finished=True,
                    )
                    return RunOutcome(task=self.get_task(task_id), verified_outputs=tuple(verified_outputs))

                if on_checkpoint is not None:
                    on_checkpoint("before_step", step.id)

                ok, output_dict, verification, error_msg = self._execute_step_with_policy(
                    task_id=task_id,
                    step=step,
                    tool_name=tool.name,
                    tool_version=tool.version,
                    parsed_args=parsed_args,
                    execute_fn=lambda t=tool, a=parsed_args: t.execute(a, self._context),
                    verify_fn=lambda out, t=tool, a=parsed_args: t.verify(a, out, self._context),
                    op_hash=op_hash,
                    level=decision.effective_level,
                    tainted=tracker.tainted,
                    approval_id=None if consumed is None else consumed.id,
                    idempotent=tool.idempotent,
                    cancel_event=cancel_event,
                )

                if on_checkpoint is not None:
                    on_checkpoint("after_step", step.id)

                if cancel_event.is_set():
                    self._mark_cancelled(task_id, step.id)
                    return RunOutcome(task=self.get_task(task_id), verified_outputs=tuple(verified_outputs))

                if not ok:
                    self._update_task(
                        task_id,
                        status="failed",
                        verification_status="failed",
                        error=error_msg or verification.detail,
                        finished=True,
                    )
                    return RunOutcome(task=self.get_task(task_id), verified_outputs=tuple(verified_outputs))

                if output_dict is not None:
                    verified_outputs.append((tool.name, output_dict))
                    # Tool outputs are untrusted data for subsequent steps.
                    tracker.mark_tainted(f"tool:{tool.name}")

            self._update_task(task_id, status="verifying")
            final_task = self.get_task(task_id)
            all_verified = all(
                s.status == "succeeded" and isinstance(s.verification, dict) and s.verification.get("ok") is True
                for s in final_task.steps
            )
            if all_verified:
                summary = f"Completed and verified {len(final_task.steps)} step(s)."
                self._update_task(
                    task_id,
                    status="succeeded",
                    verification_status="verified",
                    result_summary=summary,
                    finished=True,
                )
            else:
                self._update_task(
                    task_id,
                    status="failed",
                    verification_status="failed",
                    error="Not all steps passed verification.",
                    finished=True,
                )
            return RunOutcome(task=self.get_task(task_id), verified_outputs=tuple(verified_outputs))
        finally:
            with self._cancel_lock:
                self._cancel_events.pop(task_id, None)

    def _execute_step_with_policy(
        self,
        *,
        task_id: str,
        step: StepRecord,
        tool_name: str,
        tool_version: str,
        parsed_args: ToolInput,
        execute_fn: Callable[[], ToolOutput],
        verify_fn: Callable[[ToolOutput], Verification],
        op_hash: str,
        level: int,
        tainted: bool,
        approval_id: str | None,
        idempotent: bool,
        cancel_event: threading.Event,
    ) -> tuple[bool, dict[str, Any] | None, Verification, str | None]:
        max_attempts = 1 + (self._max_idempotent_retries if idempotent else 0)
        args_json = _json(parsed_args.model_dump(mode="json"))
        last_error: str | None = None
        last_ver = Verification(ok=False, detail="Step did not execute.")

        for attempt in range(1, max_attempts + 1):
            if cancel_event.is_set():
                return False, None, Verification(ok=False, detail="Cancelled."), "Cancelled."

            self._update_step(step.id, status="running", increment_attempt=True, started_if_null=True)
            exec_id = self._start_execution(
                task_id=task_id,
                step_id=step.id,
                approval_id=approval_id,
                tool_name=tool_name,
                tool_version=tool_version,
                args_json=args_json,
                args_hash=op_hash,
                level=level,
                tainted=tainted,
            )
            try:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    output = pool.submit(execute_fn).result(timeout=self._step_timeout_s)
                verification = verify_fn(output)
                output_dict = output.model_dump(mode="json")
                if verification.ok:
                    self._finish_execution(exec_id, status="succeeded", result_json=_json(output_dict))
                    self._update_step(
                        step.id,
                        status="succeeded",
                        verification=verification.model_dump(mode="json"),
                        finished=True,
                    )
                    return True, output_dict, verification, None
                last_ver = verification
                last_error = verification.detail
                self._finish_execution(exec_id, status="failed", result_json=_json(output_dict), error=last_error)
            except FuturesTimeoutError:
                last_error = f"Step timed out after {self._step_timeout_s:.1f}s."
                last_ver = Verification(ok=False, detail=last_error)
                self._finish_execution(exec_id, status="timed_out", error=last_error)
            except ToolError as exc:
                last_error = exc.detail
                last_ver = Verification(ok=False, detail=exc.detail)
                self._finish_execution(exec_id, status="failed", error=exc.detail)
            except Exception as exc:
                last_error = f"Unexpected tool error: {type(exc).__name__}."
                last_ver = Verification(ok=False, detail=last_error)
                self._finish_execution(exec_id, status="failed", error=last_error)

            if attempt < max_attempts and idempotent:
                continue
            break

        self._update_step(
            step.id,
            status="failed",
            verification=last_ver.model_dump(mode="json"),
            finished=True,
        )
        return False, None, last_ver, last_error

    # ------------------------------------------------------------------ sqlite helpers
    def _update_task(
        self,
        task_id: str,
        *,
        status: TaskStatus,
        verification_status: Literal["unverified", "verified", "failed"] | None = None,
        result_summary: str | None = None,
        error: str | None = None,
        started_if_null: bool = False,
        finished: bool = False,
    ) -> None:
        now = self._clock()
        conn = migrate.connect(self._database)
        try:
            conn.execute(
                """
                UPDATE tasks
                SET status = ?,
                    updated_at = ?,
                    verification_status = COALESCE(?, verification_status),
                    result_summary = COALESCE(?, result_summary),
                    error = COALESCE(?, error),
                    started_at = CASE WHEN ? THEN COALESCE(started_at, ?) ELSE started_at END,
                    finished_at = CASE WHEN ? THEN ? ELSE finished_at END
                WHERE id = ?
                """,
                (
                    status,
                    now,
                    verification_status,
                    result_summary,
                    error,
                    1 if started_if_null else 0,
                    now,
                    1 if finished else 0,
                    now,
                    task_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def _update_step(
        self,
        step_id: str,
        *,
        status: StepStatus,
        verification: dict[str, Any] | None = None,
        increment_attempt: bool = False,
        started_if_null: bool = False,
        finished: bool = False,
    ) -> None:
        now = self._clock()
        ver_json = None if verification is None else _json(verification)
        conn = migrate.connect(self._database)
        try:
            conn.execute(
                """
                UPDATE task_steps
                SET status = ?,
                    verification_json = COALESCE(?, verification_json),
                    attempt_count = attempt_count + ?,
                    started_at = CASE WHEN ? THEN COALESCE(started_at, ?) ELSE started_at END,
                    finished_at = CASE WHEN ? THEN ? ELSE finished_at END
                WHERE id = ?
                """,
                (
                    status,
                    ver_json,
                    1 if increment_attempt else 0,
                    1 if started_if_null else 0,
                    now,
                    1 if finished else 0,
                    now,
                    step_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def _mark_cancelled(self, task_id: str, step_id: str) -> None:
        self._update_step(step_id, status="cancelled", finished=True)
        self._update_task(task_id, status="cancelled", error="Cancelled by user.", finished=True)

    def _start_execution(
        self,
        *,
        task_id: str,
        step_id: str,
        approval_id: str | None,
        tool_name: str,
        tool_version: str,
        args_json: str,
        args_hash: str,
        level: int,
        tainted: bool,
    ) -> str:
        exec_id = new_id()
        now = self._clock()
        conn = migrate.connect(self._database)
        try:
            conn.execute(
                """
                INSERT INTO tool_executions
                    (id, task_id, step_id, approval_id, tool_name, tool_version,
                     args_json, args_hash, permission_level, tainted, status, started_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'running', ?)
                """,
                (
                    exec_id,
                    task_id,
                    step_id,
                    approval_id,
                    tool_name,
                    tool_version,
                    args_json,
                    args_hash,
                    level,
                    1 if tainted else 0,
                    now,
                ),
            )
            conn.commit()
            return exec_id
        finally:
            conn.close()

    def _finish_execution(
        self,
        exec_id: str,
        *,
        status: Literal["succeeded", "failed", "cancelled", "timed_out"],
        result_json: str | None = None,
        error: str | None = None,
    ) -> None:
        now = self._clock()
        conn = migrate.connect(self._database)
        try:
            conn.execute(
                "UPDATE tool_executions SET status = ?, result_json = ?, error = ?, finished_at = ? WHERE id = ?",
                (status, result_json, error, now, exec_id),
            )
            conn.commit()
        finally:
            conn.close()

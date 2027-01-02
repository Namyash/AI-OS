"""HTTP routes for Phase 3 tasks and approvals (M3.7)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.api.helper_calls import no_store
from backend.core.errors import DatabaseUnavailable, NotFound, Refused
from backend.database import migrate
from backend.security.guard import ApprovalError, Guard
from backend.tasks.engine import TaskEngine

TYPED_CONFIRM_PHRASE = "CONFIRM"


class TaskStepReply(BaseModel):
    id: str
    idx: int
    description: str
    tool_name: str
    permission_level: int
    status: str
    attempt_count: int
    verification: dict[str, Any] | None


class TaskReply(BaseModel):
    id: str
    objective: str
    status: str
    verification_status: str
    result_summary: str | None
    error: str | None
    steps: list[TaskStepReply]


class TaskListReply(BaseModel):
    tasks: list[TaskReply]


class ApprovalReply(BaseModel):
    id: str
    task_id: str | None
    step_id: str | None
    tool_name: str
    effective_level: int
    tainted: bool
    typed_confirmation_required: bool
    status: str
    expires_at: int
    preview: dict[str, Any]


class ApprovalListReply(BaseModel):
    approvals: list[ApprovalReply]


class DecideApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool
    confirm_text: str | None = Field(default=None, max_length=64)


class ApprovalRefused(Refused):
    code = "approval_refused"
    message = "That approval decision was refused"


def _list_tasks(database: Path) -> list[TaskReply]:
    conn = migrate.connect(database)
    try:
        rows = conn.execute(
            """
            SELECT id, objective, status, verification_status, result_summary, error
            FROM tasks ORDER BY created_at DESC LIMIT 100
            """
        ).fetchall()
        result: list[TaskReply] = []
        for trow in rows:
            tid = str(trow[0])
            srows = conn.execute(
                """
                SELECT id, idx, description, tool_name, permission_level, status, attempt_count, verification_json
                FROM task_steps WHERE task_id = ? ORDER BY idx ASC
                """,
                (tid,),
            ).fetchall()
            steps = [
                TaskStepReply(
                    id=str(s[0]),
                    idx=int(s[1]),
                    description=str(s[2]),
                    tool_name=str(s[3]),
                    permission_level=int(s[4]),
                    status=str(s[5]),
                    attempt_count=int(s[6]),
                    verification=None if s[7] is None else json.loads(str(s[7])),
                )
                for s in srows
            ]
            result.append(
                TaskReply(
                    id=tid,
                    objective=str(trow[1]),
                    status=str(trow[2]),
                    verification_status=str(trow[3]),
                    result_summary=None if trow[4] is None else str(trow[4]),
                    error=None if trow[5] is None else str(trow[5]),
                    steps=steps,
                )
            )
        return result
    finally:
        conn.close()


def _task_reply(engine: TaskEngine, task_id: str) -> TaskReply:
    task = engine.get_task(task_id)
    return TaskReply(
        id=task.id,
        objective=task.objective,
        status=task.status,
        verification_status=task.verification_status,
        result_summary=task.result_summary,
        error=task.error,
        steps=[
            TaskStepReply(
                id=s.id,
                idx=s.idx,
                description=s.description,
                tool_name=s.tool_name,
                permission_level=s.permission_level,
                status=s.status,
                attempt_count=s.attempt_count,
                verification=s.verification,
            )
            for s in task.steps
        ],
    )


def _list_pending_approvals(database: Path) -> list[ApprovalReply]:
    conn = migrate.connect(database)
    try:
        rows = conn.execute(
            """
            SELECT id, task_id, step_id, tool_name, effective_level, tainted, status, expires_at, preview_json
            FROM approvals
            WHERE status = 'pending'
            ORDER BY requested_at ASC
            """
        ).fetchall()
        return [
            ApprovalReply(
                id=str(r[0]),
                task_id=None if r[1] is None else str(r[1]),
                step_id=None if r[2] is None else str(r[2]),
                tool_name=str(r[3]),
                effective_level=int(r[4]),
                tainted=bool(r[5]),
                typed_confirmation_required=int(r[4]) == 4,
                status=str(r[6]),
                expires_at=int(r[7]),
                preview=json.loads(str(r[8])),
            )
            for r in rows
        ]
    finally:
        conn.close()


def tasks_router(database: Path, engine: TaskEngine | None = None, guard: Guard | None = None) -> APIRouter:
    router = APIRouter(dependencies=[Depends(no_store)])

    @router.get("/v1/tasks", response_model=TaskListReply)
    def list_tasks() -> TaskListReply:
        try:
            return TaskListReply(tasks=_list_tasks(database))
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.get("/v1/tasks/{task_id}", response_model=TaskReply)
    def get_task(task_id: str) -> TaskReply:
        if engine is None:
            raise NotFound
        try:
            return _task_reply(engine, task_id)
        except LookupError as exc:
            raise NotFound from exc
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.post("/v1/tasks/{task_id}/cancel", response_model=TaskReply)
    def cancel_task(task_id: str) -> TaskReply:
        if engine is None:
            raise NotFound
        try:
            engine.request_cancel(task_id)
            return _task_reply(engine, task_id)
        except LookupError as exc:
            raise NotFound from exc
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.post("/v1/tasks/{task_id}/abandon", response_model=TaskReply)
    def abandon_task(task_id: str) -> TaskReply:
        if engine is None:
            raise NotFound
        try:
            engine.abandon(task_id)
            return _task_reply(engine, task_id)
        except LookupError as exc:
            raise NotFound from exc
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.get("/v1/approvals", response_model=ApprovalListReply)
    def list_approvals() -> ApprovalListReply:
        try:
            return ApprovalListReply(approvals=_list_pending_approvals(database))
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.post("/v1/approvals/{approval_id}/decide", response_model=ApprovalReply)
    def decide_approval(approval_id: str, request: DecideApprovalRequest) -> ApprovalReply:
        active_guard = guard or Guard(database)
        try:
            # Level 4 requires typing the exact confirmation phrase so one careless click cannot approve it.
            conn = migrate.connect(database)
            try:
                row = conn.execute("SELECT effective_level FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            finally:
                conn.close()
            if row is None:
                raise ApprovalRefused("not-found", "That approval request does not exist.")
            if request.approve and int(row[0]) == 4 and (request.confirm_text or "").strip() != TYPED_CONFIRM_PHRASE:
                raise ApprovalRefused(
                    "confirmation-required",
                    f"Type {TYPED_CONFIRM_PHRASE} to approve a critical action.",
                )
            decided = active_guard.approvals.decide(approval_id, approve=request.approve)
            return ApprovalReply(
                id=decided.id,
                task_id=decided.task_id,
                step_id=decided.step_id,
                tool_name=decided.tool_name,
                effective_level=decided.effective_level,
                tainted=decided.tainted,
                typed_confirmation_required=decided.effective_level == 4,
                status=decided.status,
                expires_at=decided.expires_at,
                preview=json.loads(decided.preview_json),
            )
        except ApprovalError as exc:
            raise ApprovalRefused(exc.reason, exc.detail) from exc
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    return router

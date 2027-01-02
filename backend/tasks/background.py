"""Bounded background task runner, notifications, and end-of-task report (M6.8)."""

from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

from backend.tasks.engine import RunOutcome, TaskEngine, TaskRecord


@dataclass(frozen=True, slots=True)
class TaskNotification:
    task_id: str
    status: str
    message: str


@dataclass(frozen=True, slots=True)
class TaskReport:
    task_id: str
    status: str
    done_steps: int
    failed_steps: int
    pending_steps: int
    undo_hint: str


def build_report(task: TaskRecord, *, undo_available: bool = False) -> TaskReport:
    done = sum(1 for s in task.steps if s.status == "succeeded")
    failed = sum(1 for s in task.steps if s.status == "failed")
    pending = len(task.steps) - done - failed
    hint = "Use Undo to revert reversible file changes." if undo_available else "No undo entries recorded."
    return TaskReport(
        task_id=task.id,
        status=task.status,
        done_steps=done,
        failed_steps=failed,
        pending_steps=pending,
        undo_hint=hint,
    )


class BackgroundTaskRunner:
    """Runs multiple tasks concurrently within a fixed worker limit and records completion notifications."""

    def __init__(self, engine: TaskEngine, *, max_workers: int = 2) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        self._engine = engine
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="pai-task")
        self._lock = threading.Lock()
        self._notifications: list[TaskNotification] = []

    def submit(self, task_id: str) -> Future[RunOutcome]:
        def _run() -> RunOutcome:
            outcome = self._engine.run(task_id)
            if outcome.pending_approval is not None:
                note = TaskNotification(
                    task_id=task_id,
                    status="awaiting_approval",
                    message=f"Waiting for approval on {outcome.pending_approval.tool_name}.",
                )
            else:
                note = TaskNotification(
                    task_id=task_id,
                    status=outcome.task.status,
                    message=outcome.task.result_summary or outcome.task.error or outcome.task.status,
                )
            with self._lock:
                self._notifications.append(note)
            return outcome

        return self._pool.submit(_run)

    def drain_notifications(self) -> list[TaskNotification]:
        with self._lock:
            out = list(self._notifications)
            self._notifications.clear()
            return out

    def shutdown(self) -> None:
        self._pool.shutdown(wait=True)

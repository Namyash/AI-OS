"""Projects linking conversations, tasks, and documents together (M4.8)."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend.core.ids import new_id
from backend.database import migrate
from backend.tasks.engine import RunOutcome, TaskEngine


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


@dataclass(frozen=True, slots=True)
class Project:
    id: str
    user_id: str
    name: str
    description: str | None
    created_at: int
    archived_at: int | None


@dataclass(frozen=True, slots=True)
class ProjectContext:
    project: Project
    conversation_ids: tuple[str, ...]
    task_ids: tuple[str, ...]
    document_ids: tuple[str, ...]


class ProjectStore:
    """Manages projects that tie together conversations, tasks, and documents."""

    def __init__(self, database: Path, *, clock: Callable[[], int] = _now_ms) -> None:
        self._database = database
        self._clock = clock

    def _connect(self) -> sqlite3.Connection:
        return migrate.connect(self._database)

    def create(self, *, user_id: str, name: str, description: str | None = None) -> Project:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Project name cannot be empty.")
        project_id = new_id()
        now = self._clock()
        conn = self._connect()
        try:
            conn.execute(
                "INSERT INTO projects (id, user_id, name, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (project_id, user_id, cleaned, description, now),
            )
            conn.commit()
            return Project(
                id=project_id,
                user_id=user_id,
                name=cleaned,
                description=description,
                created_at=now,
                archived_at=None,
            )
        finally:
            conn.close()

    def list_projects(self, user_id: str, *, include_archived: bool = False) -> list[Project]:
        conn = self._connect()
        try:
            sql = "SELECT id, user_id, name, description, created_at, archived_at FROM projects WHERE user_id = ?"
            if not include_archived:
                sql += " AND archived_at IS NULL"
            sql += " ORDER BY created_at DESC"
            return [
                Project(
                    id=str(r[0]),
                    user_id=str(r[1]),
                    name=str(r[2]),
                    description=None if r[3] is None else str(r[3]),
                    created_at=int(r[4]),
                    archived_at=None if r[5] is None else int(r[5]),
                )
                for r in conn.execute(sql, (user_id,)).fetchall()
            ]
        finally:
            conn.close()

    def link_conversation(self, project_id: str, conversation_id: str) -> bool:
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE conversations SET project_id = ? WHERE id = ?",
                (project_id, conversation_id),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def link_task(self, project_id: str, task_id: str) -> bool:
        conn = self._connect()
        try:
            cur = conn.execute("UPDATE tasks SET project_id = ? WHERE id = ?", (project_id, task_id))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def link_document(self, project_id: str, document_id: str) -> bool:
        conn = self._connect()
        try:
            cur = conn.execute("UPDATE documents SET project_id = ? WHERE id = ?", (project_id, document_id))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def resolve_reference(self, user_id: str, query: str) -> tuple[Project | None, list[Project]]:
        """Resolve a phrase like 'the project we worked on' to one project, or return candidates when ambiguous."""
        projects = self.list_projects(user_id)
        if not projects:
            return None, []
        needle = query.strip().lower()
        if not needle:
            return (projects[0], projects) if len(projects) == 1 else (None, projects)
        exact = [p for p in projects if p.name.lower() == needle]
        if len(exact) == 1:
            return exact[0], exact
        partial = [
            p for p in projects if needle in p.name.lower() or (p.description and needle in p.description.lower())
        ]
        if len(partial) == 1:
            return partial[0], partial
        if partial:
            return None, partial
        return (projects[0], projects) if len(projects) == 1 else (None, projects)

    def context_of(self, project_id: str) -> ProjectContext | None:
        conn = self._connect()
        try:
            prow = conn.execute(
                "SELECT id, user_id, name, description, created_at, archived_at FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
            if prow is None:
                return None
            convs = tuple(
                str(r[0])
                for r in conn.execute(
                    "SELECT id FROM conversations WHERE project_id = ? ORDER BY updated_at DESC", (project_id,)
                )
            )
            tasks = tuple(
                str(r[0])
                for r in conn.execute(
                    "SELECT id FROM tasks WHERE project_id = ? ORDER BY created_at DESC", (project_id,)
                )
            )
            docs = tuple(
                str(r[0])
                for r in conn.execute(
                    "SELECT id FROM documents WHERE project_id = ? ORDER BY created_at DESC", (project_id,)
                )
            )
            return ProjectContext(
                project=Project(
                    id=str(prow[0]),
                    user_id=str(prow[1]),
                    name=str(prow[2]),
                    description=None if prow[3] is None else str(prow[3]),
                    created_at=int(prow[4]),
                    archived_at=None if prow[5] is None else int(prow[5]),
                ),
                conversation_ids=convs,
                task_ids=tasks,
                document_ids=docs,
            )
        finally:
            conn.close()


def resume_task_with_recheck(engine: TaskEngine, task_id: str) -> RunOutcome:
    """Re-verify already completed steps before resuming an interrupted task (M4.8)."""
    task = engine.get_task(task_id)
    for step in task.steps:
        if step.status == "succeeded":
            ver = step.verification
            if not isinstance(ver, dict) or ver.get("ok") is not True:
                # Downgrade unverified completed step so it is checked and re-run safely.
                conn = migrate.connect(engine._database)
                try:
                    conn.execute(
                        "UPDATE task_steps SET status = 'pending', verification_json = ? WHERE id = ?",
                        (json.dumps({"ok": False, "detail": "Re-check required before resuming."}), step.id),
                    )
                    conn.commit()
                finally:
                    conn.close()
    return engine.run(task_id)

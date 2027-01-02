"""Tests for M4.8 projects linking conversations, tasks, and documents + resuming interrupted tasks."""

from __future__ import annotations

from pathlib import Path

from backend.core.ids import new_id
from backend.database import migrate
from backend.memory.conversations import Conversations
from backend.memory.documents import DocumentIndexer
from backend.memory.projects import ProjectStore, resume_task_with_recheck
from backend.security.guard import Guard
from backend.tasks.engine import PlannedStep, TaskEngine
from backend.tools.contract import ToolContext
from backend.tools.files_write import UndoLog, file_write_tools
from backend.tools.registry import ToolRegistry


def _setup(tmp_path: Path):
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
    return db, root, user_id


def test_projects_link_items_resolve_references_and_resume_interrupted_task(tmp_path: Path) -> None:
    db, root, user_id = _setup(tmp_path)
    projects = ProjectStore(db)
    convs = Conversations(db)

    alpha = projects.create(user_id=user_id, name="Alpha Research", description="Privacy benchmarking")
    beta = projects.create(user_id=user_id, name="Beta Website", description="Static portfolio")

    # Resolve unambiguous vs ambiguous reference
    found, _ = projects.resolve_reference(user_id, "privacy")
    assert found is not None and found.id == alpha.id
    ambiguous, candidates = projects.resolve_reference(user_id, "")
    assert ambiguous is None and len(candidates) == 2

    # Link conversation, document, and interrupted task
    conv1, _ = convs.ask(None, "Start Alpha benchmark")
    projects.link_conversation(alpha.id, conv1.id)

    doc_file = root / "notes.txt"
    doc_file.write_text("Benchmark results pending.", encoding="utf-8")
    DocumentIndexer(db).sync_folders(user_id, [root], project_id=alpha.id)

    undo = UndoLog()
    reg = ToolRegistry()
    for tool in file_write_tools(undo):
        reg.register(tool)
    guard = Guard(db)
    guard.permissions.grant(user_id=user_id, capability="fs.write", scope=str(root), max_level=2, mode="allow")
    engine = TaskEngine(db, reg, guard, ToolContext(allowed_roots=(root,)))
    task = engine.create_task(
        user_id=user_id,
        objective="Create Alpha output folder",
        steps=[PlannedStep(description="Make folder", tool_name="fs.mkdir", args={"path": "alpha-out"})],
        conversation_id=conv1.id,
    )
    projects.link_task(alpha.id, task.id)

    ctx = projects.context_of(alpha.id)
    assert ctx is not None
    assert ctx.conversation_ids == (conv1.id,)
    assert ctx.task_ids == (task.id,)
    assert len(ctx.document_ids) == 1
    assert projects.context_of(beta.id).task_ids == ()

    # Resume task from a brand-new conversation with re-check
    conv2, _ = convs.ask(None, "Continue Alpha project")
    projects.link_conversation(alpha.id, conv2.id)
    conn = migrate.connect(db)
    conn.execute("UPDATE tasks SET status = 'interrupted' WHERE id = ?", (task.id,))
    conn.commit()
    conn.close()

    outcome = resume_task_with_recheck(engine, task.id)
    assert outcome.task.status == "succeeded"
    assert (root / "alpha-out").is_dir()

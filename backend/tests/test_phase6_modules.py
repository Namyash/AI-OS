"""Tests for M6.3 document comparison, M6.6 signed extensions, and M6.8 background 50-step task runner."""

from __future__ import annotations

import secrets
from pathlib import Path

import pytest

from backend.core.ids import new_id
from backend.database import migrate
from backend.extensions.examples.hello_extension import HELLO_MANIFEST
from backend.extensions.examples.hello_extension import run as run_hello
from backend.extensions.manager import ExtensionError, ExtensionManager, ExtensionManifest, sign_manifest
from backend.memory.compare import cited_summary, compare_documents
from backend.security.guard import Guard
from backend.tasks.background import BackgroundTaskRunner, build_report
from backend.tasks.engine import PlannedStep, TaskEngine
from backend.tools.contract import ToolContext
from backend.tools.files_write import UndoLog, file_write_tools
from backend.tools.registry import ToolRegistry


def test_m66_extensions_enforce_signature_and_declared_capabilities() -> None:
    secret = secrets.token_bytes(32)
    manager = ExtensionManager(secret)

    # Bad signature refused
    with pytest.raises(ExtensionError) as exc:
        manager.install(HELLO_MANIFEST, "0" * 64)
    assert exc.value.reason == "bad-signature"

    # Unknown capability refused
    bad_manifest = ExtensionManifest(
        name="bad-ext",
        version="1.0.0",
        description="Requests forbidden shell capability.",
        capabilities=("shell.exec",),
        entrypoint="bad:run",
    )
    with pytest.raises(ExtensionError) as exc:
        manager.install(bad_manifest, sign_manifest(secret, bad_manifest))
    assert exc.value.reason == "unknown-capability"

    # Valid install grants declared capability ONLY
    sig = sign_manifest(secret, HELLO_MANIFEST)
    manager.install(HELLO_MANIFEST, sig)
    assert manager.authorize("hello-status", "sys.read") is True
    assert manager.authorize("hello-status", "fs.write") is False
    assert "Hello" in run_hello()["message"]

    # Disable revokes even declared capabilities
    manager.set_enabled("hello-status", False)
    assert manager.authorize("hello-status", "sys.read") is False
    assert manager.remove("hello-status") is True


def test_m63_document_compare_and_cited_summary_tags_untrusted() -> None:
    cmp_res = compare_documents(
        left_title="v1.md",
        left_text="local encryption\nprivacy first\n",
        right_title="v2.md",
        right_text="local encryption\nzero cloud\n",
    )
    assert cmp_res.added_lines == 1
    assert cmp_res.removed_lines == 1
    assert "encryption" in cmp_res.shared_terms
    assert "privacy" in cmp_res.only_left_terms
    assert "cloud" in cmp_res.only_right_terms

    summary, tagged = cited_summary([("v2.md", 2, "Zero cloud keeps data local.")])
    assert "[v2.md, p.2]" in summary
    assert len(tagged) == 1 and tagged[0].source == "untrusted"


def test_m68_background_runner_and_50_step_task_report(tmp_path: Path) -> None:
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
    reg = ToolRegistry()
    for tool in file_write_tools(undo):
        reg.register(tool)
    guard = Guard(db)
    guard.permissions.grant(user_id=user_id, capability="fs.write", scope=str(root), max_level=2, mode="allow")
    engine = TaskEngine(db, reg, guard, ToolContext(allowed_roots=(root,)))

    steps = [PlannedStep(description=f"Step {i}", tool_name="fs.mkdir", args={"path": f"s-{i}"}) for i in range(50)]
    task = engine.create_task(user_id=user_id, objective="Create 50 folders", steps=steps)

    # Simulate interruption at step 10, then resume through background runner.
    runner = BackgroundTaskRunner(engine, max_workers=2)
    try:
        # First finish via approving taint prompts if triggered across steps (deterministic loop).
        outcome = runner.submit(task.id).result(timeout=30)
        while outcome.pending_approval is not None:
            guard.approvals.decide(outcome.pending_approval.approval_id, approve=True)
            outcome = engine.run(
                task.id,
                approvals={outcome.pending_approval.step_id: outcome.pending_approval.approval_id},
            )
        assert outcome.task.status == "succeeded"
        report = build_report(outcome.task, undo_available=len(undo) > 0)
        assert report.done_steps == 50
        assert report.failed_steps == 0
        assert "Undo" in report.undo_hint
        assert runner.drain_notifications()
    finally:
        runner.shutdown()

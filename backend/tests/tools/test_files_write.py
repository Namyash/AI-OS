"""Tests for M3.5 reversible file tools, trash, sorting, and exact undo."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.tools.contract import ToolContext, ToolError
from backend.tools.files_write import TRASH_DIR_NAME, UndoLog, file_write_tools
from backend.tools.registry import ToolRegistry


def _setup(tmp_path: Path):
    root = tmp_path / "workspace"
    root.mkdir()
    undo = UndoLog()
    registry = ToolRegistry()
    for tool in file_write_tools(undo):
        registry.register(tool)
    ctx = ToolContext(allowed_roots=(root,))
    return root, undo, registry, ctx


def _run(registry: ToolRegistry, ctx: ToolContext, name: str, args: dict[str, object]):
    tool, parsed = registry.validate_args(name, args)
    out = tool.execute(parsed, ctx)
    ver = tool.verify(parsed, out, ctx)
    assert ver.ok is True, f"{name}: {ver.detail}"
    return out


def test_mkdir_write_copy_move_rename_all_undo_exactly(tmp_path: Path) -> None:
    root, undo, reg, ctx = _setup(tmp_path)

    # mkdir nested + undo
    _run(reg, ctx, "fs.mkdir", {"path": "a/b"})
    assert (root / "a" / "b").is_dir()
    undo.undo_last()
    assert not (root / "a").exists()

    # write new file + undo
    _run(reg, ctx, "fs.write", {"path": "note.txt", "content": "v1"})
    assert (root / "note.txt").read_text(encoding="utf-8") == "v1"
    # overwrite + undo restores v1
    _run(reg, ctx, "fs.write", {"path": "note.txt", "content": "v2 changed"})
    assert (root / "note.txt").read_text(encoding="utf-8") == "v2 changed"
    undo.undo_last()
    assert (root / "note.txt").read_text(encoding="utf-8") == "v1"

    # copy + undo
    _run(reg, ctx, "fs.copy", {"src": "note.txt", "dest": "note-copy.txt"})
    assert (root / "note-copy.txt").read_text(encoding="utf-8") == "v1"
    undo.undo_last()
    assert not (root / "note-copy.txt").exists()

    # move + undo
    _run(reg, ctx, "fs.move", {"src": "note.txt", "dest": "moved/note.txt"})
    assert (root / "moved" / "note.txt").exists()
    assert not (root / "note.txt").exists()
    undo.undo_last()
    assert (root / "note.txt").read_text(encoding="utf-8") == "v1"

    # rename + undo
    _run(reg, ctx, "fs.rename", {"path": "note.txt", "new_name": "renamed.txt"})
    assert (root / "renamed.txt").exists()
    undo.undo_last()
    assert (root / "note.txt").read_text(encoding="utf-8") == "v1"

    # undo initial write removes note.txt completely
    undo.undo_last()
    assert not (root / "note.txt").exists()


def test_sort_by_category_previews_and_undoes_completely(tmp_path: Path) -> None:
    root, undo, reg, ctx = _setup(tmp_path)
    (root / "report.pdf").write_text("pdf", encoding="utf-8")
    (root / "photo.png").write_text("png", encoding="utf-8")
    (root / "app.py").write_text("print(1)", encoding="utf-8")

    sort_tool, sort_args = reg.validate_args("fs.sort_by_category", {"path": str(root)})
    preview = sort_tool.preview(sort_args, ctx)
    assert len(preview.effects) == 3

    out = sort_tool.execute(sort_args, ctx)
    assert sort_tool.verify(sort_args, out, ctx).ok is True
    assert (root / "Documents" / "report.pdf").exists()
    assert (root / "Images" / "photo.png").exists()
    assert (root / "Code" / "app.py").exists()

    undo.undo_last()
    assert (root / "report.pdf").exists()
    assert (root / "photo.png").exists()
    assert (root / "app.py").exists()
    assert not (root / "Documents").exists()
    assert not (root / "Images").exists()
    assert not (root / "Code").exists()


def test_trash_delete_restore_undo_and_empty(tmp_path: Path) -> None:
    root, undo, reg, ctx = _setup(tmp_path)
    (root / "draft.txt").write_text("keep me", encoding="utf-8")

    deleted = _run(reg, ctx, "fs.trash_delete", {"path": "draft.txt"})
    assert not (root / "draft.txt").exists()
    assert (root / TRASH_DIR_NAME / deleted.trash_id).is_dir()

    # undo trash_delete puts file back
    undo.undo_last()
    assert (root / "draft.txt").read_text(encoding="utf-8") == "keep me"

    # delete again, then restore via fs.trash_restore, then empty trash
    deleted2 = _run(reg, ctx, "fs.trash_delete", {"path": "draft.txt"})
    _run(reg, ctx, "fs.trash_restore", {"trash_id": deleted2.trash_id})
    assert (root / "draft.txt").read_text(encoding="utf-8") == "keep me"

    _run(reg, ctx, "fs.trash_delete", {"path": "draft.txt"})
    empty_tool, empty_args = reg.validate_args("fs.trash_empty", {})
    assert empty_tool.level(empty_args) == 4
    emptied = empty_tool.execute(empty_args, ctx)
    assert emptied.removed_count == 1
    assert empty_tool.verify(empty_args, emptied, ctx).ok is True


def test_write_tools_refuse_paths_outside_allowed_root(tmp_path: Path) -> None:
    root, _, reg, ctx = _setup(tmp_path)
    for name, args in (
        ("fs.mkdir", {"path": "../escape"}),
        ("fs.write", {"path": "../escape.txt", "content": "nope"}),
        ("fs.trash_delete", {"path": str(tmp_path)}),
        ("fs.rename", {"path": "missing", "new_name": "../evil"}),
    ):
        with pytest.raises(ToolError):
            _run(reg, ctx, name, args)
    assert not (tmp_path / "escape").exists()
    assert not (tmp_path / "escape.txt").exists()
    assert root.is_dir()

"""Tests for M3.1 tool contract, registry, path confinement, and read-only file/system tools."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from pydantic import ConfigDict, Field

from backend.tools.contract import (
    PermissionLevel,
    Preview,
    Tool,
    ToolContext,
    ToolError,
    ToolInput,
    ToolOutput,
    Verification,
    canonical_operation_hash,
)
from backend.tools.files_read import file_read_tools
from backend.tools.registry import ToolRegistry
from backend.tools.roots import resolve_allowed_path
from backend.tools.system_read import system_read_tools


def _registry() -> ToolRegistry:
    registry = ToolRegistry()
    for tool in (*file_read_tools(), *system_read_tools()):
        registry.register(tool)
    return registry


def test_canonical_hash_is_deterministic_and_sensitive_to_changes() -> None:
    h1 = canonical_operation_hash("fs.read", "1.0.0", {"a": 1, "b": 2})
    h2 = canonical_operation_hash("fs.read", "1.0.0", {"b": 2, "a": 1})
    h3 = canonical_operation_hash("fs.read", "1.0.0", {"a": 1, "b": 3})
    h4 = canonical_operation_hash("fs.read", "1.0.1", {"a": 1, "b": 2})
    assert len(h1) == 64
    assert h1 == h2
    assert h1 != h3
    assert h1 != h4


def test_registry_refuses_unknown_duplicates_and_loose_models() -> None:
    registry = _registry()
    with pytest.raises(ToolError) as exc:
        registry.get("shell.exec")
    assert exc.value.reason == "unknown-tool"

    with pytest.raises(ToolError) as exc:
        registry.validate_args("fs.read", {"path": "a.txt", "extra": "boom"})
    assert exc.value.reason == "invalid-args"

    with pytest.raises(ValueError, match="already registered"):
        registry.register(file_read_tools()[0])

    class LooseInput(ToolInput):
        model_config = ConfigDict(extra="allow", frozen=True)
        x: str = Field(default="")

    class LooseTool(Tool):
        name = "bad.loose"
        version = "1.0.0"
        capability = "test"
        description = "Bad tool"
        max_level: PermissionLevel = 1
        input_model = LooseInput
        output_model = ToolOutput

        def level(self, args: ToolInput) -> PermissionLevel:
            return 1

        def scope(self, args: ToolInput, ctx: ToolContext) -> str:
            return "*"

        def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
            return Preview(summary="x")

        def execute(self, args: ToolInput, ctx: ToolContext) -> ToolOutput:
            return ToolOutput()

        def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
            return Verification(ok=True, detail="ok")

    with pytest.raises(ValueError, match="extra='forbid'"):
        registry.register(LooseTool())


@pytest.mark.parametrize(
    "escape",
    [
        "",
        "   ",
        "../secret.txt",
        "sub/../../secret.txt",
        "ok.txt\x00.png",
        "bad\nname.txt",
    ],
)
def test_resolve_allowed_path_blocks_escapes_and_bad_names(tmp_path: Path, escape: str) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    (tmp_path / "secret.txt").write_text("top secret", encoding="utf-8")

    with pytest.raises(ToolError):
        resolve_allowed_path(escape, (allowed,), must_exist=False)


def test_resolve_allowed_path_blocks_absolute_outside_root(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside.txt"
    allowed.mkdir()
    outside.write_text("secret", encoding="utf-8")

    with pytest.raises(ToolError) as exc:
        resolve_allowed_path(str(outside), (allowed,))
    assert exc.value.reason == "path-outside-allowed"


def test_resolve_allowed_path_blocks_symlink_escape_when_supported(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside.txt"
    allowed.mkdir()
    outside.write_text("secret", encoding="utf-8")
    link = allowed / "sneaky.txt"
    try:
        os.symlink(outside, link)
    except OSError:
        pytest.skip("symlinks unavailable on this platform/privilege level")

    with pytest.raises(ToolError) as exc:
        resolve_allowed_path(str(link), (allowed,))
    assert exc.value.reason == "path-outside-allowed"


def test_read_only_file_tools_work_and_verify(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    sub = root / "notes"
    sub.mkdir(parents=True)
    (root / "alpha.txt").write_text("hello world\nbusiness plan", encoding="utf-8")
    (root / "copy.txt").write_text("hello world\nbusiness plan", encoding="utf-8")
    (sub / "big.bin").write_bytes(b"x" * 1024)

    ctx = ToolContext(allowed_roots=(root,))
    reg = _registry()

    tool, args = reg.validate_args("fs.list", {"path": str(root)})
    listed = tool.execute(args, ctx)
    assert [e.name for e in listed.entries] == ["alpha.txt", "copy.txt", "notes"]
    assert tool.verify(args, listed, ctx).ok is True

    tool, args = reg.validate_args("fs.read", {"path": "alpha.txt"})
    read = tool.execute(args, ctx)
    assert "business plan" in read.content
    assert tool.verify(args, read, ctx).ok is True

    tool, args = reg.validate_args("fs.search_names", {"path": str(root), "query": "BIG"})
    assert len(tool.execute(args, ctx).matches) == 1

    tool, args = reg.validate_args("fs.search_contents", {"path": str(root), "query": "business"})
    matches = tool.execute(args, ctx).matches
    assert len(matches) == 2
    assert matches[0].line_number == 2

    tool, args = reg.validate_args("fs.largest_files", {"path": str(root), "limit": 1})
    largest = tool.execute(args, ctx).files
    assert largest[0].size_bytes == 1024

    tool, args = reg.validate_args("fs.duplicates", {"path": str(root)})
    groups = tool.execute(args, ctx).groups
    assert len(groups) == 1
    assert len(groups[0].paths) == 2


def test_read_only_system_tools_work(tmp_path: Path) -> None:
    ctx = ToolContext(allowed_roots=(tmp_path,))
    reg = _registry()
    for name in ("sys.memory", "sys.processor", "sys.disk", "sys.processes"):
        tool, args = reg.validate_args(name, {})
        out = tool.execute(args, ctx)
        assert tool.verify(args, out, ctx).ok is True
    assert len(reg.schemas()) == 10

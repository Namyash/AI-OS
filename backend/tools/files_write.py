"""Reversible file-editing tools, trash, and byte-accurate undo (M3.5).

All paths are strictly confined via ``resolve_allowed_path``. Every mutation records an undo entry so calling
``UndoLog.undo_last()`` restores files, folders, moves, renames, permissions, and trashed items exactly as they were.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from pydantic import Field

from backend.core.ids import new_id
from backend.tools.contract import (
    PermissionLevel,
    Preview,
    Tool,
    ToolContext,
    ToolError,
    ToolInput,
    ToolOutput,
    Verification,
)
from backend.tools.roots import resolve_allowed_path

TRASH_DIR_NAME = ".pai-trash"
UNDO_DIR_NAME = ".pai-undo"
_MAX_WRITE_BYTES = 1024 * 1024

_CATEGORY_EXTENSIONS: dict[str, str] = {
    ".pdf": "Documents",
    ".doc": "Documents",
    ".docx": "Documents",
    ".txt": "Documents",
    ".md": "Documents",
    ".rtf": "Documents",
    ".odt": "Documents",
    ".png": "Images",
    ".jpg": "Images",
    ".jpeg": "Images",
    ".gif": "Images",
    ".webp": "Images",
    ".svg": "Images",
    ".mp3": "Audio",
    ".wav": "Audio",
    ".flac": "Audio",
    ".m4a": "Audio",
    ".mp4": "Videos",
    ".mkv": "Videos",
    ".mov": "Videos",
    ".webm": "Videos",
    ".zip": "Archives",
    ".tar": "Archives",
    ".gz": "Archives",
    ".7z": "Archives",
    ".csv": "Spreadsheets",
    ".xls": "Spreadsheets",
    ".xlsx": "Spreadsheets",
    ".ods": "Spreadsheets",
    ".py": "Code",
    ".js": "Code",
    ".ts": "Code",
    ".json": "Code",
    ".html": "Code",
    ".css": "Code",
}


def _category_for(path: Path) -> str:
    return _CATEGORY_EXTENSIONS.get(path.suffix.lower(), "Other")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _trash_root(ctx: ToolContext) -> Path:
    return Path(os.path.realpath(ctx.allowed_roots[0])) / TRASH_DIR_NAME


def _undo_root(ctx: ToolContext) -> Path:
    root = Path(os.path.realpath(ctx.allowed_roots[0])) / UNDO_DIR_NAME
    root.mkdir(parents=True, exist_ok=True)
    return root


@dataclass(frozen=True, slots=True)
class UndoEntry:
    id: str
    kind: str
    data: dict[str, object]


@dataclass(slots=True)
class UndoLog:
    """LIFO undo stack for reversible file mutations."""

    _entries: list[UndoEntry] = field(default_factory=list)

    def push(self, kind: str, data: dict[str, object]) -> UndoEntry:
        entry = UndoEntry(id=new_id(), kind=kind, data=data)
        self._entries.append(entry)
        return entry

    def __len__(self) -> int:
        return len(self._entries)

    def undo_last(self) -> UndoEntry | None:
        if not self._entries:
            return None
        entry = self._entries.pop()
        self._apply_undo(entry)
        return entry

    def undo_all(self) -> int:
        count = 0
        while self.undo_last() is not None:
            count += 1
        return count

    def _apply_undo(self, entry: UndoEntry) -> None:
        kind = entry.kind
        data = entry.data
        if kind == "mkdir":
            created = data["created"]
            if isinstance(created, list):
                for raw in reversed(created):
                    folder = Path(str(raw))
                    if folder.is_dir():
                        with contextlib.suppress(OSError):
                            folder.rmdir()
        elif kind == "write":
            target = Path(str(data["path"]))
            backup = data.get("backup")
            if backup is None:
                target.unlink(missing_ok=True)
            else:
                shutil.copy2(str(backup), target)
                Path(str(backup)).unlink(missing_ok=True)
        elif kind == "copy":
            dest = Path(str(data["dest"]))
            backup = data.get("backup")
            if backup is None:
                if dest.is_dir():
                    shutil.rmtree(dest, ignore_errors=True)
                else:
                    dest.unlink(missing_ok=True)
            else:
                shutil.copy2(str(backup), dest)
                Path(str(backup)).unlink(missing_ok=True)
        elif kind in {"move", "rename"}:
            src = Path(str(data["src"]))
            dest = Path(str(data["dest"]))
            if dest.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dest), str(src))
            backup = data.get("backup")
            if backup is not None:
                shutil.copy2(str(backup), dest)
                Path(str(backup)).unlink(missing_ok=True)
        elif kind == "sort":
            moves = data["moves"]
            if isinstance(moves, list):
                for item in reversed(moves):
                    if not isinstance(item, dict):
                        continue
                    src = Path(str(item["src"]))
                    dest = Path(str(item["dest"]))
                    if dest.exists():
                        src.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(dest), str(src))
            created_dirs = data["created_dirs"]
            if isinstance(created_dirs, list):
                for raw_dir in reversed(created_dirs):
                    folder = Path(str(raw_dir))
                    if folder.is_dir():
                        with contextlib.suppress(OSError):
                            folder.rmdir()
        elif kind == "chmod":
            target = Path(str(data["path"]))
            old_mode = data["old_mode"]
            if isinstance(old_mode, int) and target.exists():
                os.chmod(target, old_mode)
        elif kind == "trash_delete":
            src = Path(str(data["src"]))
            trashed = Path(str(data["trashed"]))
            meta = Path(str(data["meta"]))
            if trashed.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(trashed), str(src))
            meta.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                trashed.parent.rmdir()
        elif kind == "trash_restore":
            src = Path(str(data["src"]))
            trashed = Path(str(data["trashed"]))
            meta_file = Path(str(data["meta"]))
            meta_content = str(data["meta_content"])
            if src.exists():
                trashed.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(trashed))
                meta_file.write_text(meta_content, encoding="utf-8")


# ------------------------------------------------------------------ fs.mkdir
class PathInput(ToolInput):
    path: str = Field(min_length=1, max_length=1024)


class MkdirOutput(ToolOutput):
    path: str
    created: bool


class MkdirTool(Tool):
    name = "fs.mkdir"
    version = "1.0.0"
    capability = "fs.write"
    description = "Create a folder (and missing parent folders) inside an allowed directory."
    max_level: PermissionLevel = 2
    idempotent = True
    input_model = PathInput
    output_model = MkdirOutput

    def __init__(self, undo_log: UndoLog) -> None:
        self._undo = undo_log

    def level(self, args: ToolInput) -> PermissionLevel:
        return 2

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(PathInput, args).path, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        target = self.scope(args, ctx)
        return Preview(summary=f"Create folder {target}", targets=(target,), effects=("mkdir",), reversible=True)

    def execute(self, args: ToolInput, ctx: ToolContext) -> MkdirOutput:
        target = resolve_allowed_path(cast(PathInput, args).path, ctx.allowed_roots, must_exist=False)
        if target.exists():
            if not target.is_dir():
                raise ToolError("exists-as-file", "A file already exists at that path.")
            return MkdirOutput(path=str(target), created=False)
        missing: list[str] = []
        cursor = target
        while not cursor.exists() and cursor != cursor.parent:
            missing.append(str(cursor))
            cursor = cursor.parent
        missing.reverse()
        target.mkdir(parents=True, exist_ok=True)
        self._undo.push("mkdir", {"created": missing})
        return MkdirOutput(path=str(target), created=True)

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        target = resolve_allowed_path(cast(PathInput, args).path, ctx.allowed_roots, must_exist=False)
        ok = target.is_dir()
        return Verification(ok=ok, detail="Folder exists." if ok else "Folder could not be confirmed.")


# ------------------------------------------------------------------ fs.write
class WriteFileInput(ToolInput):
    path: str = Field(min_length=1, max_length=1024)
    content: str = Field(max_length=_MAX_WRITE_BYTES)


class WriteFileOutput(ToolOutput):
    path: str
    bytes_written: int
    sha256: str


class WriteFileTool(Tool):
    name = "fs.write"
    version = "1.0.0"
    capability = "fs.write"
    description = "Write UTF-8 text to a file inside an allowed directory (backs up previous bytes for undo)."
    max_level: PermissionLevel = 2
    idempotent = True
    input_model = WriteFileInput
    output_model = WriteFileOutput

    def __init__(self, undo_log: UndoLog) -> None:
        self._undo = undo_log

    def level(self, args: ToolInput) -> PermissionLevel:
        return 2

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(WriteFileInput, args).path, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        parsed = cast(WriteFileInput, args)
        target = self.scope(args, ctx)
        return Preview(
            summary=f"Write {len(parsed.content.encode())} bytes to {target}",
            targets=(target,),
            effects=("write",),
            reversible=True,
        )

    def execute(self, args: ToolInput, ctx: ToolContext) -> WriteFileOutput:
        parsed = cast(WriteFileInput, args)
        target = resolve_allowed_path(parsed.path, ctx.allowed_roots, must_exist=False)
        data = parsed.content.encode("utf-8")
        if len(data) > _MAX_WRITE_BYTES:
            raise ToolError("too-large", "File content exceeds the write limit.")
        backup_path: str | None = None
        if target.exists():
            if not target.is_file():
                raise ToolError("not-a-file", "That path is not a regular file.")
            backup = _undo_root(ctx) / f"{new_id()}.bak"
            shutil.copy2(target, backup)
            backup_path = str(backup)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        self._undo.push("write", {"path": str(target), "backup": backup_path})
        return WriteFileOutput(path=str(target), bytes_written=len(data), sha256=_sha256_bytes(data))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        parsed = cast(WriteFileInput, args)
        out = cast(WriteFileOutput, output)
        target = resolve_allowed_path(parsed.path, ctx.allowed_roots, must_exist=False)
        if not target.is_file():
            return Verification(ok=False, detail="Written file is missing.")
        ok = _sha256_bytes(target.read_bytes()) == out.sha256
        return Verification(ok=ok, detail="Written bytes verified by SHA-256." if ok else "File content mismatch.")


# ------------------------------------------------------------------ fs.copy / move / rename
class SrcDestInput(ToolInput):
    src: str = Field(min_length=1, max_length=1024)
    dest: str = Field(min_length=1, max_length=1024)


class TransferOutput(ToolOutput):
    src: str
    dest: str


class CopyTool(Tool):
    name = "fs.copy"
    version = "1.0.0"
    capability = "fs.write"
    description = "Copy a file inside allowed folders."
    max_level: PermissionLevel = 2
    idempotent = False
    input_model = SrcDestInput
    output_model = TransferOutput

    def __init__(self, undo_log: UndoLog) -> None:
        self._undo = undo_log

    def level(self, args: ToolInput) -> PermissionLevel:
        return 2

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(SrcDestInput, args).dest, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        parsed = cast(SrcDestInput, args)
        src = str(resolve_allowed_path(parsed.src, ctx.allowed_roots, must_exist=False))
        dest = str(resolve_allowed_path(parsed.dest, ctx.allowed_roots, must_exist=False))
        return Preview(summary=f"Copy {src} to {dest}", targets=(src, dest), effects=("copy",), reversible=True)

    def execute(self, args: ToolInput, ctx: ToolContext) -> TransferOutput:
        parsed = cast(SrcDestInput, args)
        src = resolve_allowed_path(parsed.src, ctx.allowed_roots)
        dest = resolve_allowed_path(parsed.dest, ctx.allowed_roots, must_exist=False)
        if not src.is_file():
            raise ToolError("not-a-file", "Only regular files can be copied with fs.copy.")
        backup_path: str | None = None
        if dest.exists() and dest.is_file():
            backup = _undo_root(ctx) / f"{new_id()}.bak"
            shutil.copy2(dest, backup)
            backup_path = str(backup)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        self._undo.push("copy", {"dest": str(dest), "backup": backup_path})
        return TransferOutput(src=str(src), dest=str(dest))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        out = cast(TransferOutput, output)
        src, dest = Path(out.src), Path(out.dest)
        ok = src.is_file() and dest.is_file() and _sha256_bytes(src.read_bytes()) == _sha256_bytes(dest.read_bytes())
        return Verification(ok=ok, detail="Copy verified." if ok else "Copy did not match source.")


class MoveTool(Tool):
    name = "fs.move"
    version = "1.0.0"
    capability = "fs.write"
    description = "Move a file or folder inside allowed folders."
    max_level: PermissionLevel = 2
    idempotent = False
    input_model = SrcDestInput
    output_model = TransferOutput

    def __init__(self, undo_log: UndoLog) -> None:
        self._undo = undo_log

    def level(self, args: ToolInput) -> PermissionLevel:
        return 2

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(SrcDestInput, args).dest, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        parsed = cast(SrcDestInput, args)
        src = str(resolve_allowed_path(parsed.src, ctx.allowed_roots, must_exist=False))
        dest = str(resolve_allowed_path(parsed.dest, ctx.allowed_roots, must_exist=False))
        return Preview(summary=f"Move {src} to {dest}", targets=(src, dest), effects=("move",), reversible=True)

    def execute(self, args: ToolInput, ctx: ToolContext) -> TransferOutput:
        parsed = cast(SrcDestInput, args)
        src = resolve_allowed_path(parsed.src, ctx.allowed_roots)
        dest = resolve_allowed_path(parsed.dest, ctx.allowed_roots, must_exist=False)
        if dest.exists():
            raise ToolError("destination-exists", "Something already exists at the destination.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        self._undo.push("move", {"src": str(src), "dest": str(dest), "backup": None})
        return TransferOutput(src=str(src), dest=str(dest))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        out = cast(TransferOutput, output)
        ok = Path(out.dest).exists() and not Path(out.src).exists()
        return Verification(ok=ok, detail="Move verified." if ok else "Move outcome could not be confirmed.")


class RenameInput(ToolInput):
    path: str = Field(min_length=1, max_length=1024)
    new_name: str = Field(min_length=1, max_length=255)


class RenameTool(Tool):
    name = "fs.rename"
    version = "1.0.0"
    capability = "fs.write"
    description = "Rename a file or folder in place inside an allowed directory."
    max_level: PermissionLevel = 2
    idempotent = False
    input_model = RenameInput
    output_model = TransferOutput

    def __init__(self, undo_log: UndoLog) -> None:
        self._undo = undo_log

    def level(self, args: ToolInput) -> PermissionLevel:
        return 2

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(RenameInput, args).path, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        parsed = cast(RenameInput, args)
        src = resolve_allowed_path(parsed.path, ctx.allowed_roots, must_exist=False)
        if "/" in parsed.new_name or "\\" in parsed.new_name or parsed.new_name in {".", ".."}:
            raise ToolError("invalid-name", "The new name must be a single file or folder name.")
        dest = src.parent / parsed.new_name
        return Preview(summary=f"Rename {src.name} to {dest.name}", targets=(str(src), str(dest)), effects=("rename",))

    def execute(self, args: ToolInput, ctx: ToolContext) -> TransferOutput:
        parsed = cast(RenameInput, args)
        if "/" in parsed.new_name or "\\" in parsed.new_name or parsed.new_name in {".", ".."}:
            raise ToolError("invalid-name", "The new name must be a single file or folder name.")
        src = resolve_allowed_path(parsed.path, ctx.allowed_roots)
        dest = resolve_allowed_path(str(src.parent / parsed.new_name), ctx.allowed_roots, must_exist=False)
        if dest.exists():
            raise ToolError("destination-exists", "A file or folder with that name already exists.")
        src.rename(dest)
        self._undo.push("rename", {"src": str(src), "dest": str(dest), "backup": None})
        return TransferOutput(src=str(src), dest=str(dest))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        out = cast(TransferOutput, output)
        ok = Path(out.dest).exists() and not Path(out.src).exists()
        return Verification(ok=ok, detail="Rename verified." if ok else "Rename could not be confirmed.")


# ------------------------------------------------------------------ fs.sort_by_category
class SortMove(ToolOutput):
    src: str
    dest: str
    category: str


class SortOutput(ToolOutput):
    folder: str
    moved: tuple[SortMove, ...]


class SortByCategoryTool(Tool):
    name = "fs.sort_by_category"
    version = "1.0.0"
    capability = "fs.write"
    description = "Sort top-level files of a folder into category subfolders with one plan and undo."
    max_level: PermissionLevel = 2
    idempotent = False
    input_model = PathInput
    output_model = SortOutput

    def __init__(self, undo_log: UndoLog) -> None:
        self._undo = undo_log

    def _plan_moves(self, folder: Path) -> list[SortMove]:
        moves: list[SortMove] = []
        for entry in sorted(folder.iterdir(), key=lambda p: p.name):
            if not entry.is_file() or entry.is_symlink():
                continue
            category = _category_for(entry)
            dest = folder / category / entry.name
            if dest.exists():
                continue
            moves.append(SortMove(src=str(entry), dest=str(dest), category=category))
        return moves

    def level(self, args: ToolInput) -> PermissionLevel:
        return 2

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(PathInput, args).path, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        folder = resolve_allowed_path(cast(PathInput, args).path, ctx.allowed_roots)
        if not folder.is_dir():
            raise ToolError("not-a-directory", "That path is not a folder.")
        moves = self._plan_moves(folder)
        return Preview(
            summary=f"Sort {len(moves)} file(s) in {folder} by category",
            targets=tuple(m.src for m in moves[:25]),
            effects=tuple(f"{Path(m.src).name} -> {m.category}/" for m in moves[:25]),
            reversible=True,
        )

    def execute(self, args: ToolInput, ctx: ToolContext) -> SortOutput:
        folder = resolve_allowed_path(cast(PathInput, args).path, ctx.allowed_roots)
        if not folder.is_dir():
            raise ToolError("not-a-directory", "That path is not a folder.")
        moves = self._plan_moves(folder)
        created_dirs: list[str] = []
        applied: list[dict[str, str]] = []
        for move in moves:
            cat_dir = Path(move.dest).parent
            if not cat_dir.exists():
                cat_dir.mkdir(parents=True, exist_ok=True)
                created_dirs.append(str(cat_dir))
            shutil.move(move.src, move.dest)
            applied.append({"src": move.src, "dest": move.dest})
        self._undo.push("sort", {"moves": applied, "created_dirs": created_dirs})
        return SortOutput(folder=str(folder), moved=tuple(moves))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        out = cast(SortOutput, output)
        ok = all(Path(m.dest).exists() and not Path(m.src).exists() for m in out.moved)
        return Verification(
            ok=ok,
            detail=f"Sorted {len(out.moved)} file(s)." if ok else "Some moved files could not be confirmed.",
        )


# ------------------------------------------------------------------ fs.chmod (level 3)
class ChmodInput(ToolInput):
    path: str = Field(min_length=1, max_length=1024)
    mode_octal: str = Field(pattern=r"^[0-7]{3,4}$")


class ChmodOutput(ToolOutput):
    path: str
    old_mode: int
    new_mode: int


class ChmodTool(Tool):
    name = "fs.chmod"
    version = "1.0.0"
    capability = "fs.chmod"
    description = "Change POSIX permission bits on a file or folder (always requires approval)."
    max_level: PermissionLevel = 3
    idempotent = True
    input_model = ChmodInput
    output_model = ChmodOutput

    def __init__(self, undo_log: UndoLog) -> None:
        self._undo = undo_log

    def level(self, args: ToolInput) -> PermissionLevel:
        return 3

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(ChmodInput, args).path, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        parsed = cast(ChmodInput, args)
        target = self.scope(args, ctx)
        return Preview(
            summary=f"Change permissions on {target} to {parsed.mode_octal}",
            targets=(target,),
            effects=(f"chmod {parsed.mode_octal}",),
            reversible=True,
        )

    def execute(self, args: ToolInput, ctx: ToolContext) -> ChmodOutput:
        parsed = cast(ChmodInput, args)
        target = resolve_allowed_path(parsed.path, ctx.allowed_roots)
        old_mode = target.stat().st_mode & 0o7777
        new_mode = int(parsed.mode_octal, 8)
        os.chmod(target, new_mode)
        self._undo.push("chmod", {"path": str(target), "old_mode": old_mode})
        return ChmodOutput(path=str(target), old_mode=old_mode, new_mode=new_mode)

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        out = cast(ChmodOutput, output)
        target = resolve_allowed_path(out.path, ctx.allowed_roots, must_exist=False)
        ok = target.exists()
        if ok and os.name == "posix":
            ok = (target.stat().st_mode & 0o7777) == out.new_mode
        return Verification(ok=ok, detail="Permissions updated." if ok else "Permissions mismatch.")


# ------------------------------------------------------------------ trash tools
class TrashDeleteOutput(ToolOutput):
    trash_id: str
    original_path: str
    trashed_path: str


class TrashDeleteTool(Tool):
    name = "fs.trash_delete"
    version = "1.0.0"
    capability = "fs.delete"
    description = "Move a file or folder to the trash so it can be restored (always requires approval)."
    max_level: PermissionLevel = 3
    idempotent = False
    input_model = PathInput
    output_model = TrashDeleteOutput

    def __init__(self, undo_log: UndoLog) -> None:
        self._undo = undo_log

    def level(self, args: ToolInput) -> PermissionLevel:
        return 3

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(PathInput, args).path, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        target = self.scope(args, ctx)
        return Preview(
            summary=f"Move {target} to trash",
            targets=(target,),
            effects=("move-to-trash",),
            reversible=True,
        )

    def execute(self, args: ToolInput, ctx: ToolContext) -> TrashDeleteOutput:
        src = resolve_allowed_path(cast(PathInput, args).path, ctx.allowed_roots)
        trash_id = new_id()
        slot = _trash_root(ctx) / trash_id
        slot.mkdir(parents=True, exist_ok=True)
        trashed = slot / src.name
        meta = slot / "meta.json"
        shutil.move(str(src), str(trashed))
        meta.write_text(json.dumps({"original_path": str(src), "name": src.name}), encoding="utf-8")
        self._undo.push("trash_delete", {"src": str(src), "trashed": str(trashed), "meta": str(meta)})
        return TrashDeleteOutput(trash_id=trash_id, original_path=str(src), trashed_path=str(trashed))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        out = cast(TrashDeleteOutput, output)
        ok = Path(out.trashed_path).exists() and not Path(out.original_path).exists()
        return Verification(ok=ok, detail="Moved to trash." if ok else "Trash move could not be confirmed.")


class TrashRestoreInput(ToolInput):
    trash_id: str = Field(min_length=1, max_length=64)


class TrashRestoreOutput(ToolOutput):
    trash_id: str
    restored_path: str


class TrashRestoreTool(Tool):
    name = "fs.trash_restore"
    version = "1.0.0"
    capability = "fs.write"
    description = "Restore an item from the trash back to its original path."
    max_level: PermissionLevel = 2
    idempotent = False
    input_model = TrashRestoreInput
    output_model = TrashRestoreOutput

    def __init__(self, undo_log: UndoLog) -> None:
        self._undo = undo_log

    def level(self, args: ToolInput) -> PermissionLevel:
        return 2

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(_trash_root(ctx))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        trash_id = cast(TrashRestoreInput, args).trash_id
        return Preview(summary=f"Restore trashed item {trash_id}", targets=(trash_id,), effects=("restore",))

    def execute(self, args: ToolInput, ctx: ToolContext) -> TrashRestoreOutput:
        trash_id = cast(TrashRestoreInput, args).trash_id
        if "/" in trash_id or "\\" in trash_id or ".." in trash_id:
            raise ToolError("invalid-trash-id", "Invalid trash identifier.")
        slot = _trash_root(ctx) / trash_id
        meta_file = slot / "meta.json"
        if not meta_file.is_file():
            raise ToolError("not-found", "That trash item does not exist.")
        meta_content = meta_file.read_text(encoding="utf-8")
        meta = json.loads(meta_content)
        original = resolve_allowed_path(str(meta["original_path"]), ctx.allowed_roots, must_exist=False)
        trashed = slot / str(meta["name"])
        if not trashed.exists():
            raise ToolError("not-found", "The trashed file is missing.")
        if original.exists():
            raise ToolError("destination-exists", "Something already exists at the original path.")
        original.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(trashed), str(original))
        meta_file.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            slot.rmdir()
        self._undo.push(
            "trash_restore",
            {"src": str(original), "trashed": str(trashed), "meta": str(meta_file), "meta_content": meta_content},
        )
        return TrashRestoreOutput(trash_id=trash_id, restored_path=str(original))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        out = cast(TrashRestoreOutput, output)
        ok = Path(out.restored_path).exists()
        return Verification(ok=ok, detail="Item restored." if ok else "Restored item is missing.")


class EmptyInput(ToolInput):
    pass


class TrashEmptyOutput(ToolOutput):
    removed_count: int


class TrashEmptyTool(Tool):
    name = "fs.trash_empty"
    version = "1.0.0"
    capability = "fs.delete"
    description = "Permanently delete everything in the trash (critical: always requires typed confirmation)."
    max_level: PermissionLevel = 4
    idempotent = True
    input_model = EmptyInput
    output_model = TrashEmptyOutput

    def level(self, args: ToolInput) -> PermissionLevel:
        return 4

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(_trash_root(ctx))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        root = _trash_root(ctx)
        count = sum(1 for _ in root.iterdir()) if root.is_dir() else 0
        return Preview(
            summary=f"Permanently delete {count} item(s) from the trash",
            targets=(str(root),),
            effects=("permanent-delete",),
            reversible=False,
        )

    def execute(self, args: ToolInput, ctx: ToolContext) -> TrashEmptyOutput:
        root = _trash_root(ctx)
        if not root.is_dir():
            return TrashEmptyOutput(removed_count=0)
        removed = 0
        for item in list(root.iterdir()):
            if item.is_dir() and not item.is_symlink():
                shutil.rmtree(item)
            else:
                item.unlink(missing_ok=True)
            removed += 1
        return TrashEmptyOutput(removed_count=removed)

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        root = _trash_root(ctx)
        ok = (not root.is_dir()) or not any(root.iterdir())
        return Verification(ok=ok, detail="Trash is empty." if ok else "Some items remain in the trash.")


def file_write_tools(undo_log: UndoLog) -> tuple[Tool, ...]:
    return (
        MkdirTool(undo_log),
        WriteFileTool(undo_log),
        CopyTool(undo_log),
        MoveTool(undo_log),
        RenameTool(undo_log),
        SortByCategoryTool(undo_log),
        ChmodTool(undo_log),
        TrashDeleteTool(undo_log),
        TrashRestoreTool(undo_log),
        TrashEmptyTool(),
    )

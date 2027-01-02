"""Read-only workspace file browser API (M6.7), strictly confined to ``workspace_dir``."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from backend.api.helper_calls import no_store
from backend.core.errors import Refused
from backend.tools.contract import ToolError
from backend.tools.roots import is_within_roots, resolve_allowed_path

_MAX_PREVIEW_BYTES = 32 * 1024
_MAX_ENTRIES = 200


class FileEntryReply(BaseModel):
    name: str
    path: str
    kind: str
    size_bytes: int


class FileListReply(BaseModel):
    root: str
    current: str
    parent: str | None
    entries: list[FileEntryReply]


class FilePreviewReply(BaseModel):
    path: str
    name: str
    content: str
    truncated: bool


class FilesRefused(Refused):
    code = "files_refused"
    message = "That file request was refused"


def files_router(workspace_dir: Path) -> APIRouter:
    router = APIRouter(prefix="/v1/files", dependencies=[Depends(no_store)])

    @router.get("", response_model=FileListReply)
    def list_dir(path: str = Query(default=".", max_length=1024)) -> FileListReply:
        workspace_dir.mkdir(parents=True, exist_ok=True)
        roots = (workspace_dir,)
        canonical_root = Path(os.path.realpath(workspace_dir))
        try:
            target = resolve_allowed_path(path, roots, must_exist=True)
        except ToolError as exc:
            raise FilesRefused(exc.reason, exc.detail) from exc
        if not target.is_dir():
            raise FilesRefused("not-a-directory", "That path is not a folder.")

        canon_list = [canonical_root]
        entries: list[FileEntryReply] = []
        with os.scandir(target) as scan:
            for item in sorted(scan, key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower())):
                if len(entries) >= _MAX_ENTRIES:
                    break
                try:
                    item_path = Path(item.path)
                    if item.is_symlink() and not is_within_roots(item_path, canon_list):
                        continue
                    stat = item.stat(follow_symlinks=False)
                    kind = "dir" if item.is_dir(follow_symlinks=False) else "file"
                    rel = Path(os.path.realpath(item_path)).relative_to(canonical_root).as_posix()
                    entries.append(FileEntryReply(name=item.name, path=rel, kind=kind, size_bytes=stat.st_size))
                except OSError:
                    continue

        rel_current = "." if target == canonical_root else target.relative_to(canonical_root).as_posix()
        parent = None if target == canonical_root else (target.parent.relative_to(canonical_root).as_posix() or ".")
        return FileListReply(root=str(canonical_root), current=rel_current, parent=parent, entries=entries)

    @router.get("/preview", response_model=FilePreviewReply)
    def preview_file(path: str = Query(min_length=1, max_length=1024)) -> FilePreviewReply:
        workspace_dir.mkdir(parents=True, exist_ok=True)
        try:
            target = resolve_allowed_path(path, (workspace_dir,), must_exist=True)
        except ToolError as exc:
            raise FilesRefused(exc.reason, exc.detail) from exc
        if not target.is_file():
            raise FilesRefused("not-a-file", "Only regular files can be previewed.")
        with target.open("rb") as handle:
            raw = handle.read(_MAX_PREVIEW_BYTES + 1)
        truncated = len(raw) > _MAX_PREVIEW_BYTES
        content = raw[:_MAX_PREVIEW_BYTES].decode("utf-8", errors="replace")
        return FilePreviewReply(path=path, name=target.name, content=content, truncated=truncated)

    return router

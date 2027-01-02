"""Level-1 read-only file tools, strictly confined to ``ctx.allowed_roots`` (M3.1)."""

from __future__ import annotations

import hashlib
import os
from collections import defaultdict
from pathlib import Path
from typing import cast

from pydantic import Field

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
from backend.tools.roots import is_within_roots, resolve_allowed_path, safe_walk_files

_MAX_READ_BYTES = 128 * 1024
_MAX_HASH_FILE_BYTES = 64 * 1024 * 1024


class _PathInput(ToolInput):
    path: str = Field(min_length=1, max_length=1024)


class ListEntry(ToolOutput):
    name: str
    kind: str
    size_bytes: int


class ListOutput(ToolOutput):
    path: str
    entries: tuple[ListEntry, ...]
    truncated: bool


class ListFilesTool(Tool):
    name = "fs.list"
    version = "1.0.0"
    capability = "fs.read"
    description = "List files and folders inside an allowed directory."
    max_level: PermissionLevel = 1
    idempotent = True
    input_model = _PathInput
    output_model = ListOutput

    def level(self, args: ToolInput) -> PermissionLevel:
        return 1

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        path = cast(_PathInput, args).path
        return str(resolve_allowed_path(path, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        target = self.scope(args, ctx)
        return Preview(summary=f"List entries in {target}", targets=(target,), effects=("read-only",))

    def execute(self, args: ToolInput, ctx: ToolContext) -> ListOutput:
        folder = resolve_allowed_path(cast(_PathInput, args).path, ctx.allowed_roots)
        if not folder.is_dir():
            raise ToolError("not-a-directory", "That path is not a folder.")
        roots = [Path(os.path.realpath(root)) for root in ctx.allowed_roots]
        items: list[ListEntry] = []
        truncated = False
        with os.scandir(folder) as entries:
            for entry in sorted(entries, key=lambda item: item.name):
                if len(items) >= ctx.max_entries:
                    truncated = True
                    break
                try:
                    entry_path = Path(entry.path)
                    if entry.is_symlink() and not is_within_roots(entry_path, roots):
                        continue
                    stat = entry.stat(follow_symlinks=False)
                    kind = (
                        "symlink"
                        if entry.is_symlink()
                        else ("dir" if entry.is_dir(follow_symlinks=False) else "file")
                    )
                    items.append(ListEntry(name=entry.name, kind=kind, size_bytes=stat.st_size))
                except OSError:
                    continue
        return ListOutput(path=str(folder), entries=tuple(items), truncated=truncated)

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        target = resolve_allowed_path(cast(_PathInput, args).path, ctx.allowed_roots, must_exist=False)
        ok = target.is_dir()
        return Verification(ok=ok, detail="Folder exists and was listed." if ok else "Folder is no longer present.")


class ReadFileInput(ToolInput):
    path: str = Field(min_length=1, max_length=1024)
    max_bytes: int = Field(default=16 * 1024, ge=1, le=_MAX_READ_BYTES)


class ReadFileOutput(ToolOutput):
    path: str
    content: str
    truncated: bool
    bytes_read: int


class ReadFileTool(Tool):
    name = "fs.read"
    version = "1.0.0"
    capability = "fs.read"
    description = "Read UTF-8 text from a file inside an allowed folder."
    max_level: PermissionLevel = 1
    idempotent = True
    input_model = ReadFileInput
    output_model = ReadFileOutput

    def level(self, args: ToolInput) -> PermissionLevel:
        return 1

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(ReadFileInput, args).path, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        target = self.scope(args, ctx)
        return Preview(summary=f"Read text from {target}", targets=(target,), effects=("read-only",))

    def execute(self, args: ToolInput, ctx: ToolContext) -> ReadFileOutput:
        parsed = cast(ReadFileInput, args)
        file_path = resolve_allowed_path(parsed.path, ctx.allowed_roots)
        if not file_path.is_file():
            raise ToolError("not-a-file", "That path is not a regular file.")
        limit = min(parsed.max_bytes, ctx.max_output_bytes)
        with file_path.open("rb") as handle:
            raw = handle.read(limit + 1)
        truncated = len(raw) > limit
        chunk = raw[:limit]
        content = chunk.decode("utf-8", errors="replace")
        return ReadFileOutput(path=str(file_path), content=content, truncated=truncated, bytes_read=len(chunk))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        target = resolve_allowed_path(cast(ReadFileInput, args).path, ctx.allowed_roots, must_exist=False)
        ok = target.is_file()
        return Verification(ok=ok, detail="File exists and was read." if ok else "File is no longer present.")


class SearchInput(ToolInput):
    path: str = Field(min_length=1, max_length=1024)
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=50, ge=1, le=200)


class SearchNamesOutput(ToolOutput):
    matches: tuple[str, ...]


class SearchNamesTool(Tool):
    name = "fs.search_names"
    version = "1.0.0"
    capability = "fs.read"
    description = "Find files whose name contains a case-insensitive query string."
    max_level: PermissionLevel = 1
    idempotent = True
    input_model = SearchInput
    output_model = SearchNamesOutput

    def level(self, args: ToolInput) -> PermissionLevel:
        return 1

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(SearchInput, args).path, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        parsed = cast(SearchInput, args)
        target = self.scope(args, ctx)
        return Preview(
            summary=f"Search names matching '{parsed.query}' under {target}",
            targets=(target,),
            effects=("read-only",),
        )

    def execute(self, args: ToolInput, ctx: ToolContext) -> SearchNamesOutput:
        parsed = cast(SearchInput, args)
        folder = resolve_allowed_path(parsed.path, ctx.allowed_roots)
        if not folder.is_dir():
            raise ToolError("not-a-directory", "That path is not a folder.")
        needle = parsed.query.lower()
        found: list[str] = []
        for file_path in safe_walk_files(folder, ctx.allowed_roots, max_files=ctx.max_scan_files):
            if needle in file_path.name.lower():
                found.append(str(file_path))
                if len(found) >= parsed.limit:
                    break
        return SearchNamesOutput(matches=tuple(found))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        target = resolve_allowed_path(cast(SearchInput, args).path, ctx.allowed_roots, must_exist=False)
        ok = target.is_dir()
        return Verification(ok=ok, detail="Search folder verified." if ok else "Search folder missing.")


class ContentMatch(ToolOutput):
    path: str
    line_number: int
    snippet: str


class SearchContentsOutput(ToolOutput):
    matches: tuple[ContentMatch, ...]


class SearchContentsTool(Tool):
    name = "fs.search_contents"
    version = "1.0.0"
    capability = "fs.read"
    description = "Search text contents of files inside an allowed folder."
    max_level: PermissionLevel = 1
    idempotent = True
    input_model = SearchInput
    output_model = SearchContentsOutput

    def level(self, args: ToolInput) -> PermissionLevel:
        return 1

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(SearchInput, args).path, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        parsed = cast(SearchInput, args)
        target = self.scope(args, ctx)
        return Preview(
            summary=f"Search file contents for '{parsed.query}' under {target}",
            targets=(target,),
            effects=("read-only",),
        )

    def execute(self, args: ToolInput, ctx: ToolContext) -> SearchContentsOutput:
        parsed = cast(SearchInput, args)
        folder = resolve_allowed_path(parsed.path, ctx.allowed_roots)
        if not folder.is_dir():
            raise ToolError("not-a-directory", "That path is not a folder.")
        needle = parsed.query.lower()
        matches: list[ContentMatch] = []
        for file_path in safe_walk_files(folder, ctx.allowed_roots, max_files=ctx.max_scan_files):
            try:
                if file_path.stat().st_size > _MAX_READ_BYTES:
                    continue
                text = file_path.read_bytes().decode("utf-8", errors="ignore")
            except OSError:
                continue
            for idx, line in enumerate(text.splitlines(), start=1):
                if needle in line.lower():
                    matches.append(ContentMatch(path=str(file_path), line_number=idx, snippet=line.strip()[:200]))
                    if len(matches) >= parsed.limit:
                        return SearchContentsOutput(matches=tuple(matches))
        return SearchContentsOutput(matches=tuple(matches))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        target = resolve_allowed_path(cast(SearchInput, args).path, ctx.allowed_roots, must_exist=False)
        ok = target.is_dir()
        return Verification(ok=ok, detail="Search folder verified." if ok else "Search folder missing.")


class LargestFilesInput(ToolInput):
    path: str = Field(min_length=1, max_length=1024)
    limit: int = Field(default=20, ge=1, le=200)


class FileSizeItem(ToolOutput):
    path: str
    size_bytes: int


class LargestFilesOutput(ToolOutput):
    files: tuple[FileSizeItem, ...]


class LargestFilesTool(Tool):
    name = "fs.largest_files"
    version = "1.0.0"
    capability = "fs.read"
    description = "Find the largest files inside an allowed folder."
    max_level: PermissionLevel = 1
    idempotent = True
    input_model = LargestFilesInput
    output_model = LargestFilesOutput

    def level(self, args: ToolInput) -> PermissionLevel:
        return 1

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(LargestFilesInput, args).path, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        target = self.scope(args, ctx)
        return Preview(summary=f"Find largest files under {target}", targets=(target,), effects=("read-only",))

    def execute(self, args: ToolInput, ctx: ToolContext) -> LargestFilesOutput:
        parsed = cast(LargestFilesInput, args)
        folder = resolve_allowed_path(parsed.path, ctx.allowed_roots)
        if not folder.is_dir():
            raise ToolError("not-a-directory", "That path is not a folder.")
        sizes: list[FileSizeItem] = []
        for file_path in safe_walk_files(folder, ctx.allowed_roots, max_files=ctx.max_scan_files):
            try:
                sizes.append(FileSizeItem(path=str(file_path), size_bytes=file_path.stat().st_size))
            except OSError:
                continue
        sizes.sort(key=lambda item: (-item.size_bytes, item.path))
        return LargestFilesOutput(files=tuple(sizes[: parsed.limit]))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        target = resolve_allowed_path(cast(LargestFilesInput, args).path, ctx.allowed_roots, must_exist=False)
        ok = target.is_dir()
        return Verification(ok=ok, detail="Folder verified." if ok else "Folder missing.")


class DuplicateGroup(ToolOutput):
    sha256: str
    size_bytes: int
    paths: tuple[str, ...]


class DuplicatesOutput(ToolOutput):
    groups: tuple[DuplicateGroup, ...]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(64 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class DuplicatesTool(Tool):
    name = "fs.duplicates"
    version = "1.0.0"
    capability = "fs.read"
    description = "Find duplicate files inside an allowed folder by size and SHA-256."
    max_level: PermissionLevel = 1
    idempotent = True
    input_model = _PathInput
    output_model = DuplicatesOutput

    def level(self, args: ToolInput) -> PermissionLevel:
        return 1

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return str(resolve_allowed_path(cast(_PathInput, args).path, ctx.allowed_roots, must_exist=False))

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        target = self.scope(args, ctx)
        return Preview(summary=f"Scan for duplicate files under {target}", targets=(target,), effects=("read-only",))

    def execute(self, args: ToolInput, ctx: ToolContext) -> DuplicatesOutput:
        folder = resolve_allowed_path(cast(_PathInput, args).path, ctx.allowed_roots)
        if not folder.is_dir():
            raise ToolError("not-a-directory", "That path is not a folder.")
        by_size: dict[int, list[Path]] = defaultdict(list)
        for file_path in safe_walk_files(folder, ctx.allowed_roots, max_files=ctx.max_scan_files):
            try:
                size = file_path.stat().st_size
                if 0 < size <= _MAX_HASH_FILE_BYTES:
                    by_size[size].append(file_path)
            except OSError:
                continue
        groups: list[DuplicateGroup] = []
        for size, candidates in sorted(by_size.items()):
            if len(candidates) < 2:
                continue
            by_hash: dict[str, list[str]] = defaultdict(list)
            for candidate in candidates:
                try:
                    by_hash[_sha256_file(candidate)].append(str(candidate))
                except OSError:
                    continue
            for digest, paths in sorted(by_hash.items()):
                if len(paths) >= 2:
                    groups.append(DuplicateGroup(sha256=digest, size_bytes=size, paths=tuple(sorted(paths))))
        return DuplicatesOutput(groups=tuple(groups))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        target = resolve_allowed_path(cast(_PathInput, args).path, ctx.allowed_roots, must_exist=False)
        ok = target.is_dir()
        return Verification(ok=ok, detail="Folder verified." if ok else "Folder missing.")


def file_read_tools() -> tuple[Tool, ...]:
    return (
        ListFilesTool(),
        ReadFileTool(),
        SearchNamesTool(),
        SearchContentsTool(),
        LargestFilesTool(),
        DuplicatesTool(),
    )

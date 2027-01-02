"""Strict path confinement for all file tools: nothing leaves ``allowed_roots``."""

from __future__ import annotations

import os
from pathlib import Path

from backend.tools.contract import ToolError


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _canonical_roots(allowed_roots: tuple[Path, ...]) -> list[Path]:
    if not allowed_roots:
        raise ToolError("no-allowed-roots", "No folders have been allowed for file access.")
    return [Path(os.path.realpath(root)) for root in allowed_roots]


def is_within_roots(candidate: Path, roots: list[Path]) -> bool:
    resolved = Path(os.path.realpath(candidate))
    return any(resolved == root or resolved.is_relative_to(root) for root in roots)


def resolve_allowed_path(
    raw: str,
    allowed_roots: tuple[Path, ...],
    *,
    must_exist: bool = True,
) -> Path:
    """Resolve ``raw`` and guarantee it stays inside one of ``allowed_roots``.

    Refuses empty strings, control/null characters, ``..`` escapes, and symlinks pointing outside the allowed roots.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ToolError("invalid-path", "A path cannot be empty.")
    if _has_control_chars(raw):
        raise ToolError("invalid-path", "The path contains control characters.")

    roots = _canonical_roots(allowed_roots)
    candidate = Path(raw)
    if not candidate.is_absolute():
        # Anchor relative paths to the first allowed root.
        candidate = roots[0] / candidate

    # Reject any path component that is a symlink pointing outside allowed roots.
    resolved = Path(os.path.realpath(candidate))
    if not any(resolved == root or resolved.is_relative_to(root) for root in roots):
        raise ToolError("path-outside-allowed", "That path is outside the allowed folders.")

    if must_exist and not resolved.exists():
        raise ToolError("not-found", "That file or folder does not exist.")
    return resolved


def safe_walk_files(root: Path, allowed_roots: tuple[Path, ...], *, max_files: int) -> list[Path]:
    """Yield regular files under ``root`` without following symlinks outside ``allowed_roots``."""
    roots = _canonical_roots(allowed_roots)
    files: list[Path] = []
    seen_dirs: set[Path] = set()
    stack: list[Path] = [Path(os.path.realpath(root))]

    while stack and len(files) < max_files:
        current = stack.pop()
        if current in seen_dirs:
            continue
        if not is_within_roots(current, roots):
            continue
        seen_dirs.add(current)
        try:
            with os.scandir(current) as entries:
                sorted_entries = sorted(entries, key=lambda entry: entry.name)
                for entry in sorted_entries:
                    entry_path = Path(entry.path)
                    if entry.is_symlink():
                        target = Path(os.path.realpath(entry_path))
                        if not is_within_roots(target, roots):
                            continue
                        if target.is_file() and len(files) < max_files:
                            files.append(target)
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry_path)
                    elif entry.is_file(follow_symlinks=False) and len(files) < max_files:
                        files.append(entry_path)
        except OSError:
            continue

    return files

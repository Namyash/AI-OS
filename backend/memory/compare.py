"""Document comparison and cited multi-source summary helpers (M6.3)."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from backend.security.taint import TaggedText

_WORD_RE = re.compile(r"[a-zA-Z0-9]{3,}")


@dataclass(frozen=True, slots=True)
class DocumentComparison:
    left_title: str
    right_title: str
    added_lines: int
    removed_lines: int
    shared_terms: tuple[str, ...]
    only_left_terms: tuple[str, ...]
    only_right_terms: tuple[str, ...]
    diff_preview: tuple[str, ...]


def compare_documents(
    *,
    left_title: str,
    left_text: str,
    right_title: str,
    right_text: str,
    max_diff_lines: int = 40,
) -> DocumentComparison:
    left_lines = left_text.splitlines()
    right_lines = right_text.splitlines()
    diff = list(
        difflib.unified_diff(
            left_lines,
            right_lines,
            fromfile=left_title,
            tofile=right_title,
            lineterm="",
        )
    )
    added = sum(1 for line in diff if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff if line.startswith("-") and not line.startswith("---"))

    left_words = {w.lower() for w in _WORD_RE.findall(left_text)}
    right_words = {w.lower() for w in _WORD_RE.findall(right_text)}
    return DocumentComparison(
        left_title=left_title,
        right_title=right_title,
        added_lines=added,
        removed_lines=removed,
        shared_terms=tuple(sorted(left_words & right_words)[:25]),
        only_left_terms=tuple(sorted(left_words - right_words)[:25]),
        only_right_terms=tuple(sorted(right_words - left_words)[:25]),
        diff_preview=tuple(diff[:max_diff_lines]),
    )


def cited_summary(excerpts: list[tuple[str, int | None, str]]) -> tuple[str, list[TaggedText]]:
    """Build a deterministic cited summary and tag every excerpt as untrusted data."""
    lines: list[str] = []
    tagged: list[TaggedText] = []
    for title, page, text in excerpts:
        snippet = " ".join(text.split())[:180]
        cite = f"{title}, p.{page}" if page is not None else title
        lines.append(f"- [{cite}] {snippet}")
        tagged.append(TaggedText(text=text, source="untrusted", label=f"doc:{cite}"))
    return "\n".join(lines), tagged

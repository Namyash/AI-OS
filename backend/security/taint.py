"""Monotonic taint tracking for prompt-injection defense (M3.2).

Any untrusted text (file contents, web pages, tool outputs, retrieved memories derived from them) entering a turn
permanently marks the turn tainted. A tainted turn cannot become clean again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

SourceKind = Literal["user", "untrusted"]


@dataclass(frozen=True, slots=True)
class TaggedText:
    text: str
    source: SourceKind
    label: str = ""


@dataclass(slots=True)
class TaintTracker:
    """Tracks whether untrusted data has influenced the current turn."""

    _sources: set[str] = field(default_factory=set)

    @property
    def tainted(self) -> bool:
        return bool(self._sources)

    @property
    def sources(self) -> tuple[str, ...]:
        return tuple(sorted(self._sources))

    def observe(self, item: TaggedText) -> bool:
        """Record a piece of text entering the turn. Returns True if the turn is now tainted."""
        if item.source == "untrusted":
            self._sources.add(item.label.strip() or "untrusted-source")
        return self.tainted

    def mark_tainted(self, label: str) -> None:
        self._sources.add(label.strip() or "untrusted-source")

    def merge(self, other: TaintTracker) -> None:
        """Propagate taint from another tracker (monotonic union)."""
        self._sources.update(other._sources)

"""Post-answer memory proposal extractor routed strictly through ``MemoryStore`` gates (M4.6)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from backend.memory.facts import MemoryCategory, MemoryItem, MemoryRefused, MemoryStore

_PATTERNS: tuple[tuple[re.Pattern[str], MemoryCategory, float], ...] = (
    (re.compile(r"(?i)\bremember\s+that\s+(.{4,200})"), "instruction", 0.95),
    (re.compile(r"(?i)\bi\s+(?:always\s+)?prefer\s+(.{4,200})"), "preference", 0.85),
    (re.compile(r"(?i)\bmy\s+project\s+is\s+(.{4,200})"), "project", 0.85),
    (re.compile(r"(?i)\bwe\s+decided\s+(?:to\s+)?(.{4,200})"), "decision", 0.80),
    (re.compile(r"(?i)\bi\s+usually\s+(.{4,200})"), "workflow", 0.60),  # uncertain -> pending_review
)


@dataclass(frozen=True, slots=True)
class ProposalOutcome:
    stored: tuple[MemoryItem, ...]
    rejected: tuple[tuple[str, str], ...]  # (reason, snippet)


def extract_proposals(text: str) -> list[tuple[str, MemoryCategory, float]]:
    """Extract candidate personal facts from a single user message."""
    found: list[tuple[str, MemoryCategory, float]] = []
    for line in text.splitlines():
        cleaned = line.strip()
        if not cleaned:
            continue
        for pattern, category, confidence in _PATTERNS:
            match = pattern.search(cleaned)
            if match is not None:
                candidate = match.group(0).strip().rstrip(".")
                found.append((candidate, category, confidence))
                break
    return found


def propose_from_conversation(
    store: MemoryStore,
    *,
    user_id: str,
    user_messages: list[str],
    project_id: str | None = None,
) -> ProposalOutcome:
    """Propose memories from conversation turns; program code (never the AI) gates every write."""
    stored: list[MemoryItem] = []
    rejected: list[tuple[str, str]] = []
    for message in user_messages:
        for candidate, category, confidence in extract_proposals(message):
            try:
                item = store.add(
                    user_id=user_id,
                    content=candidate,
                    category=category,
                    origin="model_inferred",
                    confidence=confidence,
                    project_id=project_id,
                )
                stored.append(item)
            except MemoryRefused as exc:
                rejected.append((exc.reason, candidate[:60]))
    return ProposalOutcome(stored=tuple(stored), rejected=tuple(rejected))

"""Fixed context budget allocation and fresh rolling summary (M4.2).

Allocation matches PROJECT_PLAN.md / MEMORY_ARCHITECTURE.md:
- 40% recent messages
- 10% summary
- 20% memories
- 25% documents
- 5% reserve
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass


def estimate_tokens(text: str) -> int:
    """Fast deterministic token approximation (~4 chars per token)."""
    return max(1, (len(text) + 3) // 4) if text else 0


@dataclass(frozen=True, slots=True)
class BudgetSplit:
    total_tokens: int
    recent_tokens: int
    summary_tokens: int
    memories_tokens: int
    documents_tokens: int
    reserve_tokens: int


def split_budget(total_tokens: int) -> BudgetSplit:
    if total_tokens <= 0:
        raise ValueError("total_tokens must be positive")
    recent = int(total_tokens * 0.40)
    summary = int(total_tokens * 0.10)
    memories = int(total_tokens * 0.20)
    documents = int(total_tokens * 0.25)
    reserve = total_tokens - (recent + summary + memories + documents)
    return BudgetSplit(
        total_tokens=total_tokens,
        recent_tokens=recent,
        summary_tokens=summary,
        memories_tokens=memories,
        documents_tokens=documents,
        reserve_tokens=reserve,
    )


def _trim_to_tokens(items: Sequence[str], max_tokens: int, *, keep_newest: bool = True) -> list[str]:
    if max_tokens <= 0:
        return []
    ordered = list(reversed(items)) if keep_newest else list(items)
    chosen: list[str] = []
    used = 0
    for item in ordered:
        cost = estimate_tokens(item)
        if used + cost > max_tokens:
            if not chosen:
                char_cap = max_tokens * 4
                chosen.append(item[:char_cap])
            break
        chosen.append(item)
        used += cost
    if keep_newest:
        chosen.reverse()
    return chosen


def fresh_summary(
    older_messages: Sequence[str], max_tokens: int, summarizer: Callable[[str, int], str] | None = None
) -> str:
    """Rebuild summary from scratch from ``older_messages`` so errors never compound over recursive summaries."""
    if not older_messages or max_tokens <= 0:
        return ""
    joined = "\n".join(older_messages)
    if summarizer is not None:
        raw = summarizer(joined, max_tokens).strip()
        return raw[: max_tokens * 4]
    # Deterministic extractive fallback: keep compact first sentences across evenly spaced older messages.
    char_cap = max_tokens * 4
    lines: list[str] = []
    used = 0
    for msg in older_messages:
        snippet = " ".join(msg.split())[:140]
        if not snippet:
            continue
        if used + len(snippet) + 1 > char_cap:
            break
        lines.append(snippet)
        used += len(snippet) + 1
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class ContextWindow:
    split: BudgetSplit
    summary: str
    recent_messages: tuple[str, ...]
    memories: tuple[str, ...]
    documents: tuple[str, ...]
    used_tokens: int


def build_context_window(
    *,
    total_tokens: int,
    messages: Sequence[str],
    memories: Sequence[str] = (),
    documents: Sequence[str] = (),
    summarizer: Callable[[str, int], str] | None = None,
) -> ContextWindow:
    """Assemble a strictly bounded context window across all memory tiers."""
    split = split_budget(total_tokens)
    recent = _trim_to_tokens(messages, split.recent_tokens, keep_newest=True)
    older_count = max(0, len(messages) - len(recent))
    older = messages[:older_count]
    summary = fresh_summary(older, split.summary_tokens, summarizer=summarizer)
    chosen_memories = _trim_to_tokens(memories, split.memories_tokens, keep_newest=False)
    chosen_docs = _trim_to_tokens(documents, split.documents_tokens, keep_newest=False)
    used = (
        estimate_tokens(summary)
        + sum(estimate_tokens(m) for m in recent)
        + sum(estimate_tokens(m) for m in chosen_memories)
        + sum(estimate_tokens(d) for d in chosen_docs)
    )
    return ContextWindow(
        split=split,
        summary=summary,
        recent_messages=tuple(recent),
        memories=tuple(chosen_memories),
        documents=tuple(chosen_docs),
        used_tokens=used,
    )

"""Hybrid lexical (FTS5) + vector retrieval with citations, ranking, deduplication, and taint tagging (M4.5)."""

from __future__ import annotations

import math
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from backend.database import migrate
from backend.security.taint import TaggedText

_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _jaccard(a: str, b: str) -> float:
    sa = {t.lower() for t in _TOKEN_RE.findall(a)}
    sb = {t.lower() for t in _TOKEN_RE.findall(b)}
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


class VectorStore(Protocol):
    def upsert(self, item_id: str, vector: Sequence[float]) -> None: ...

    def search(self, query_vector: Sequence[float], limit: int) -> list[tuple[str, float]]: ...

    def delete(self, item_id: str) -> None: ...

    def clear(self) -> None: ...


class InMemoryVectorStore:
    """Reference vector store for tests and small collections (pluggable with sqlite-vec/Qdrant in M4.3)."""

    def __init__(self) -> None:
        self._vectors: dict[str, list[float]] = {}

    def upsert(self, item_id: str, vector: Sequence[float]) -> None:
        self._vectors[item_id] = [float(v) for v in vector]

    def search(self, query_vector: Sequence[float], limit: int) -> list[tuple[str, float]]:
        scored = [(item_id, _cosine(query_vector, vec)) for item_id, vec in self._vectors.items()]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[:limit]

    def delete(self, item_id: str) -> None:
        self._vectors.pop(item_id, None)

    def clear(self) -> None:
        self._vectors.clear()


@dataclass(frozen=True, slots=True)
class Citation:
    document_id: str
    title: str
    path: str
    page: int | None
    section: str | None


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    chunk_id: str
    text: str
    score: float
    citation: Citation

    def as_tagged_text(self) -> TaggedText:
        """All retrieved document excerpts are ALWAYS untrusted data for taint tracking."""
        page_part = f", p.{self.citation.page}" if self.citation.page is not None else ""
        return TaggedText(
            text=self.text,
            source="untrusted",
            label=f"doc:{self.citation.title}{page_part}",
        )


class HybridRetriever:
    """Combines FTS5 lexical matches with optional vector similarity, recency, and project boost."""

    def __init__(
        self,
        database: Path,
        *,
        vector_store: VectorStore | None = None,
        duplicate_threshold: float = 0.85,
    ) -> None:
        self._database = database
        self._vectors = vector_store
        self._dup_threshold = duplicate_threshold

    def search_documents(
        self,
        *,
        user_id: str,
        query: str,
        query_vector: Sequence[float] | None = None,
        project_id: str | None = None,
        limit: int = 8,
    ) -> list[EvidenceItem]:
        now_ms = time.time_ns() // 1_000_000
        scores: dict[str, float] = {}
        tokens = _TOKEN_RE.findall(query)
        conn = migrate.connect(self._database)
        try:
            if tokens:
                fts = " OR ".join(f'"{t}"' for t in tokens[:16])
                rows = conn.execute(
                    """
                    SELECT c.id, bm25(chunks_fts)
                    FROM chunks_fts
                    JOIN document_chunks c ON c.rowid = chunks_fts.rowid
                    JOIN documents d ON d.id = c.document_id
                    WHERE d.user_id = ? AND d.status = 'indexed' AND chunks_fts MATCH ?
                    ORDER BY bm25(chunks_fts) ASC
                    LIMIT ?
                    """,
                    (user_id, fts, limit * 4),
                ).fetchall()
                for rank, (chunk_id, _bm25) in enumerate(rows):
                    scores[str(chunk_id)] = max(scores.get(str(chunk_id), 0.0), 1.0 / (rank + 1))

            if self._vectors is not None and query_vector is not None:
                for chunk_id, sim in self._vectors.search(query_vector, limit * 4):
                    if sim > 0:
                        scores[chunk_id] = scores.get(chunk_id, 0.0) + sim

            if not scores:
                return []

            details: list[EvidenceItem] = []
            for chunk_id, base_score in scores.items():
                row = conn.execute(
                    """
                    SELECT c.id, c.text, c.page, c.section, d.id, d.title, d.path, d.project_id, d.indexed_at
                    FROM document_chunks c
                    JOIN documents d ON d.id = c.document_id
                    WHERE c.id = ? AND d.user_id = ? AND d.status = 'indexed'
                    """,
                    (chunk_id, user_id),
                ).fetchone()
                if row is None:
                    continue
                proj_boost = 0.25 if project_id is not None and row[7] == project_id else 0.0
                indexed_at = int(row[8] or now_ms)
                age_days = max(0.0, (now_ms - indexed_at) / 86_400_000)
                recency = 0.15 / (1.0 + age_days / 30.0)
                final_score = base_score + proj_boost + recency
                details.append(
                    EvidenceItem(
                        chunk_id=str(row[0]),
                        text=str(row[1]),
                        score=final_score,
                        citation=Citation(
                            document_id=str(row[4]),
                            title=str(row[5] or Path(str(row[6])).name),
                            path=str(row[6]),
                            page=None if row[2] is None else int(row[2]),
                            section=None if row[3] is None else str(row[3]),
                        ),
                    )
                )

            details.sort(key=lambda item: item.score, reverse=True)
            deduped: list[EvidenceItem] = []
            for item in details:
                if any(_jaccard(item.text, kept.text) >= self._dup_threshold for kept in deduped):
                    continue
                deduped.append(item)
                if len(deduped) >= limit:
                    break
            return deduped
        finally:
            conn.close()

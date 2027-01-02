"""Document indexing, fingerprint sync, stdlib text/DOCX/XLSX extraction, and atomic chunk storage (M4.4)."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend.core.ids import new_id
from backend.database import migrate
from backend.memory.budget import estimate_tokens

_TEXT_EXTENSIONS = frozenset({".txt", ".md", ".csv", ".json", ".log", ".rst", ".py", ".js", ".ts"})
_MAX_FILE_BYTES = 16 * 1024 * 1024
_MAX_XML_BYTES = 8 * 1024 * 1024
_TARGET_CHUNK_CHARS = 1600  # ~400 tokens (within 300-500 token target)
_CHUNK_OVERLAP_CHARS = 200
_WHITESPACE_RE = re.compile(r"\s+")


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(64 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _extract_xml_text(raw: bytes) -> str:
    # Safe stdlib XML parse; reject absurdly large payloads.
    if len(raw) > _MAX_XML_BYTES:
        return ""
    try:
        root = ET.fromstring(raw)  # noqa: S314 - bounded local office XML inside sandbox
    except ET.ParseError:
        return ""
    parts = [text.strip() for text in root.itertext() if text and text.strip()]
    return " ".join(parts)


def extract_document_pages(
    path: Path,
    *,
    pdf_extractor: Callable[[Path], list[tuple[int, str]]] | None = None,
) -> list[tuple[int, str]]:
    """Return list of ``(page_number, text)`` pairs without crashing on damaged or unsupported files."""
    try:
        if not path.is_file() or path.stat().st_size > _MAX_FILE_BYTES:
            return []
        suffix = path.suffix.lower()
        if suffix in _TEXT_EXTENSIONS:
            text = path.read_bytes().decode("utf-8", errors="replace").strip()
            return [(1, text)] if text else []
        if suffix == ".docx":
            with zipfile.ZipFile(path) as archive:
                if "word/document.xml" not in archive.namelist():
                    return []
                info = archive.getinfo("word/document.xml")
                if info.file_size > _MAX_XML_BYTES:
                    return []
                text = _extract_xml_text(archive.read("word/document.xml"))
                return [(1, text)] if text else []
        if suffix == ".xlsx":
            pages: list[tuple[int, str]] = []
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
                if "xl/sharedStrings.xml" in names:
                    info = archive.getinfo("xl/sharedStrings.xml")
                    if info.file_size <= _MAX_XML_BYTES:
                        shared = _extract_xml_text(archive.read("xl/sharedStrings.xml"))
                        if shared:
                            pages.append((1, shared))
                for idx, sheet in enumerate(
                    sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")),
                    start=len(pages) + 1,
                ):
                    info = archive.getinfo(sheet)
                    if info.file_size <= _MAX_XML_BYTES:
                        sheet_text = _extract_xml_text(archive.read(sheet))
                        if sheet_text:
                            pages.append((idx, sheet_text))
            return pages
        if suffix == ".pdf" and pdf_extractor is not None:
            return [(page, text) for page, text in pdf_extractor(path) if text.strip()]
        return []
    except (OSError, zipfile.BadZipFile, KeyError, ValueError):
        return []


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    idx: int
    text: str
    token_count: int
    char_start: int
    char_end: int
    page: int
    section: str | None = None


def chunk_pages(
    pages: list[tuple[int, str]],
    *,
    target_chars: int = _TARGET_CHUNK_CHARS,
    overlap_chars: int = _CHUNK_OVERLAP_CHARS,
) -> list[ChunkDraft]:
    """Cut extracted pages into overlapping ~300-500 token chunks with page & offset provenance."""
    chunks: list[ChunkDraft] = []
    idx = 0
    step = max(1, target_chars - overlap_chars)
    for page, raw_text in pages:
        text = _WHITESPACE_RE.sub(" ", raw_text).strip()
        if not text:
            continue
        start = 0
        while start < len(text):
            end = min(len(text), start + target_chars)
            piece = text[start:end].strip()
            if piece:
                chunks.append(
                    ChunkDraft(
                        idx=idx,
                        text=piece,
                        token_count=estimate_tokens(piece),
                        char_start=start,
                        char_end=end,
                        page=page,
                    )
                )
                idx += 1
            if end >= len(text):
                break
            start += step
    return chunks


@dataclass(frozen=True, slots=True)
class SyncReport:
    indexed: int
    unchanged: int
    failed: int
    removed: int


class DocumentIndexer:
    """Syncs allowed folders into ``documents`` + ``document_chunks`` atomically using SHA-256 fingerprints."""

    def __init__(
        self,
        database: Path,
        *,
        clock: Callable[[], int] = _now_ms,
        pdf_extractor: Callable[[Path], list[tuple[int, str]]] | None = None,
    ) -> None:
        self._database = database
        self._clock = clock
        self._pdf_extractor = pdf_extractor

    def _connect(self) -> sqlite3.Connection:
        return migrate.connect(self._database)

    def sync_folders(
        self,
        user_id: str,
        folders: list[Path],
        *,
        project_id: str | None = None,
    ) -> SyncReport:
        seen_paths: set[str] = set()
        indexed = unchanged = failed = 0

        for folder in folders:
            if not folder.is_dir():
                continue
            for root, _dirs, files in os.walk(folder, followlinks=False):
                for name in sorted(files):
                    path = Path(root) / name
                    if path.is_symlink():
                        continue
                    canonical = str(Path(os.path.realpath(path)))
                    seen_paths.add(canonical)
                    status = self._index_one(user_id, path, canonical, project_id=project_id)
                    if status == "indexed":
                        indexed += 1
                    elif status == "unchanged":
                        unchanged += 1
                    else:
                        failed += 1

        removed = self._remove_deleted(user_id, seen_paths)
        return SyncReport(indexed=indexed, unchanged=unchanged, failed=failed, removed=removed)

    def _index_one(self, user_id: str, path: Path, canonical: str, *, project_id: str | None) -> str:
        try:
            stat = path.stat()
            sha = _sha256_file(path)
        except OSError:
            return "failed"

        conn = self._connect()
        try:
            existing = conn.execute(
                "SELECT id, content_sha256, status FROM documents WHERE user_id = ? AND path = ?",
                (user_id, canonical),
            ).fetchone()
            if existing is not None and str(existing[1]) == sha and str(existing[2]) == "indexed":
                return "unchanged"

            pages = extract_document_pages(path, pdf_extractor=self._pdf_extractor)
            if not pages:
                self._store_failed(conn, existing, user_id, canonical, path.name, stat.st_size, sha, project_id)
                return "failed"

            chunks = chunk_pages(pages)
            now = self._clock()
            conn.execute("BEGIN IMMEDIATE")
            if existing is not None:
                doc_id = str(existing[0])
                conn.execute("DELETE FROM document_chunks WHERE document_id = ?", (doc_id,))
                conn.execute(
                    """
                    UPDATE documents
                    SET title = ?, size_bytes = ?, content_sha256 = ?, status = 'indexed',
                        error = NULL, file_modified_at = ?, indexed_at = ?, project_id = ?
                    WHERE id = ?
                    """,
                    (path.name, stat.st_size, sha, int(stat.st_mtime * 1000), now, project_id, doc_id),
                )
            else:
                doc_id = new_id()
                conn.execute(
                    """
                    INSERT INTO documents
                        (id, user_id, project_id, path, title, size_bytes, content_sha256,
                         status, file_modified_at, created_at, indexed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'indexed', ?, ?, ?)
                    """,
                    (
                        doc_id,
                        user_id,
                        project_id,
                        canonical,
                        path.name,
                        stat.st_size,
                        sha,
                        int(stat.st_mtime * 1000),
                        now,
                        now,
                    ),
                )
            for chunk in chunks:
                conn.execute(
                    """
                    INSERT INTO document_chunks
                        (id, document_id, idx, text, token_count, char_start, char_end, page, section)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id(),
                        doc_id,
                        chunk.idx,
                        chunk.text,
                        chunk.token_count,
                        chunk.char_start,
                        chunk.char_end,
                        chunk.page,
                        chunk.section,
                    ),
                )
            conn.commit()
            return "indexed"
        except BaseException:
            conn.rollback()
            return "failed"
        finally:
            conn.close()

    def _store_failed(
        self,
        conn: sqlite3.Connection,
        existing: tuple[object, ...] | None,
        user_id: str,
        canonical: str,
        title: str,
        size: int,
        sha: str,
        project_id: str | None,
    ) -> None:
        now = self._clock()
        if existing is not None:
            conn.execute(
                "UPDATE documents SET status = 'failed', error = 'Could not extract text', "
                "content_sha256 = ? WHERE id = ?",
                (sha, str(existing[0])),
            )
        else:
            conn.execute(
                """
                INSERT INTO documents
                    (id, user_id, project_id, path, title, size_bytes, content_sha256, status, error, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'failed', 'Could not extract text', ?)
                """,
                (new_id(), user_id, project_id, canonical, title, size, sha, now),
            )
        conn.commit()

    def _remove_deleted(self, user_id: str, seen_paths: set[str]) -> int:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT id, path FROM documents WHERE user_id = ?", (user_id,)).fetchall()
            to_delete = [str(r[0]) for r in rows if str(r[1]) not in seen_paths]
            if to_delete:
                conn.executemany("DELETE FROM documents WHERE id = ?", [(did,) for did in to_delete])
                conn.commit()
            return len(to_delete)
        finally:
            conn.close()

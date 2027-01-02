"""HTTP routes for Phase 4 memory management & conversation search/export (M4.1, M4.7)."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from backend.api.helper_calls import no_store
from backend.core.errors import DatabaseUnavailable, NotFound, Refused
from backend.memory.facts import MemoryCategory, MemoryItem, MemoryRefused, MemoryStore
from backend.memory.history import ConversationHistory


class MemoryItemReply(BaseModel):
    id: str
    content: str
    category: str
    origin: str
    status: str
    confidence: float
    importance: int
    user_confirmed: bool
    superseded_by: str | None
    created_at: int
    updated_at: int
    expires_at: int | None


class MemoryListReply(BaseModel):
    memories: list[MemoryItemReply]


class MemorySettingsReply(BaseModel):
    paused: bool
    disabled_categories: list[str]


class MemorySettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paused: bool
    disabled_categories: list[str] = Field(default_factory=list, max_length=16)


class AddMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=2000)
    category: MemoryCategory = "fact"
    importance: int = Field(default=3, ge=1, le=5)


class EditMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=2000)


class ConfirmMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accept: bool


class MemoryExportReply(BaseModel):
    memories: list[dict[str, Any]]


class SearchHitReply(BaseModel):
    conversation_id: str
    title: str
    snippet: str
    message_id: str
    created_at: int
    archived: bool


class SearchReply(BaseModel):
    hits: list[SearchHitReply]


class ArchiveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    archived: bool


class MemoryApiRefused(Refused):
    code = "memory_refused"
    message = "That memory change was refused"


def _to_reply(item: MemoryItem) -> MemoryItemReply:
    return MemoryItemReply(
        id=item.id,
        content=item.content,
        category=item.category,
        origin=item.origin,
        status=item.status,
        confidence=item.confidence,
        importance=item.importance,
        user_confirmed=item.user_confirmed,
        superseded_by=item.superseded_by,
        created_at=item.created_at,
        updated_at=item.updated_at,
        expires_at=item.expires_at,
    )


def memory_router(database: Path) -> APIRouter:
    router = APIRouter(dependencies=[Depends(no_store)])
    store = MemoryStore(database)
    history = ConversationHistory(database)

    @router.get("/v1/memories", response_model=MemoryListReply)
    def list_memories(q: str = Query(default="", max_length=200)) -> MemoryListReply:
        try:
            items = store.list_memories(query=q)
            return MemoryListReply(memories=[_to_reply(item) for item in items])
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.post("/v1/memories", response_model=MemoryItemReply)
    def add_memory(request: AddMemoryRequest) -> MemoryItemReply:
        try:
            item = store.add(
                user_id=request.user_id,
                content=request.content,
                category=request.category,
                origin="user_stated",
                confidence=1.0,
                importance=request.importance,
                user_confirmed=True,
            )
            return _to_reply(item)
        except MemoryRefused as exc:
            raise MemoryApiRefused(exc.reason, exc.detail) from exc
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.get("/v1/memories/settings", response_model=MemorySettingsReply)
    def get_settings() -> MemorySettingsReply:
        try:
            cfg = store.settings()
            return MemorySettingsReply(paused=cfg.paused, disabled_categories=list(cfg.disabled_categories))
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.post("/v1/memories/settings", response_model=MemorySettingsReply)
    def update_settings(request: MemorySettingsUpdate) -> MemorySettingsReply:
        try:
            cfg = store.update_settings(
                paused=request.paused,
                disabled_categories=request.disabled_categories,
            )
            return MemorySettingsReply(paused=cfg.paused, disabled_categories=list(cfg.disabled_categories))
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.get("/v1/memories/export", response_model=MemoryExportReply)
    def export_memories() -> MemoryExportReply:
        try:
            return MemoryExportReply(memories=store.export())
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.post("/v1/memories/{memory_id}/confirm", response_model=MemoryItemReply)
    def confirm_memory(memory_id: str, request: ConfirmMemoryRequest) -> MemoryItemReply:
        try:
            item = store.confirm(memory_id, accept=request.accept)
            if item is None:
                raise NotFound
            return _to_reply(item)
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.post("/v1/memories/{memory_id}/edit", response_model=MemoryItemReply)
    def edit_memory(memory_id: str, request: EditMemoryRequest) -> MemoryItemReply:
        try:
            item = store.edit(memory_id, request.content)
            if item is None:
                raise NotFound
            return _to_reply(item)
        except MemoryRefused as exc:
            raise MemoryApiRefused(exc.reason, exc.detail) from exc
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.delete("/v1/memories/{memory_id}")
    def delete_memory(memory_id: str) -> dict[str, bool]:
        try:
            if not store.delete(memory_id):
                raise NotFound
            return {"deleted": True}
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.get("/v1/conversations/search", response_model=SearchReply)
    def search_conversations(
        q: str = Query(default="", max_length=200),
        include_archived: bool = Query(default=False),
    ) -> SearchReply:
        try:
            hits = history.search(q, include_archived=include_archived)
            return SearchReply(
                hits=[
                    SearchHitReply(
                        conversation_id=h.conversation_id,
                        title=h.title,
                        snippet=h.snippet,
                        message_id=h.message_id,
                        created_at=h.created_at,
                        archived=h.archived,
                    )
                    for h in hits
                ]
            )
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.post("/v1/conversations/{conversation_id}/archive")
    def archive_conversation(conversation_id: str, request: ArchiveRequest) -> dict[str, bool]:
        try:
            now_ms = time.time_ns() // 1_000_000
            if not history.set_archived(conversation_id, archived=request.archived, now_ms=now_ms):
                raise NotFound
            return {"archived": request.archived}
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    @router.get("/v1/conversations/{conversation_id}/export")
    def export_conversation(conversation_id: str) -> dict[str, Any]:
        try:
            exported = history.export(conversation_id)
            if exported is None:
                raise NotFound
            return exported
        except sqlite3.Error as exc:
            raise DatabaseUnavailable from exc

    return router

"""The routes for the model in use: which one it is, using another one, and using none (backend/llm/assistant.py)."""

from __future__ import annotations

import logging
import sqlite3

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.api.helper_calls import no_store
from backend.core.errors import DatabaseUnavailable, ModelStoreUnavailable
from backend.llm.assistant import Assistant, AssistantState, InUse
from backend.llm.talk import Talk

logger = logging.getLogger(__name__)


class ModelInUse(BaseModel):
    file: str
    name: str


class AssistantReply(BaseModel):
    state: AssistantState
    model: ModelInUse | None
    message: str


class UseModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file: str = Field(min_length=1, max_length=255)


def assistant_router(assistant: Assistant, talk: Talk) -> APIRouter:
    router = APIRouter(prefix="/v1/assistant", dependencies=[Depends(no_store)])

    @router.get("", response_model=AssistantReply)
    def look() -> AssistantReply:
        return _reply(assistant.look())

    @router.post("", status_code=202, response_model=AssistantReply)
    def use(request: UseModel) -> AssistantReply:
        with talk.nobody_talks():
            try:
                return _reply(assistant.use(request.file))
            except sqlite3.Error as error:
                logger.error("a model cannot be used: database unreadable (%s)", error)
                raise DatabaseUnavailable from error
            except OSError as error:
                logger.error("a model cannot be used: %s", error.strerror)
                raise ModelStoreUnavailable from error

    @router.delete("", response_model=AssistantReply)
    def stop_using() -> AssistantReply:
        with talk.nobody_talks():
            return _reply(assistant.stop_using())

    return router


def _reply(now: InUse) -> AssistantReply:
    model = ModelInUse(file=now.file, name=now.name) if now.file else None
    return AssistantReply(state=now.state, model=model, message=now.message)

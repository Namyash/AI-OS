"""The routes for the local models: what is here, what lies in the disc drives, bringing a model in, and deleting one.

The store does the work, as an account that may (``model_runtime/store``); how it is asked: ``helper_calls.py``. The
list of what is here comes from ``backend/llm/library.py``.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.api.helper_calls import HelperCalls, Words, no_store
from backend.core.errors import (
    AppError,
    DatabaseUnavailable,
    ModelRefused,
    ModelStoreBusy,
    ModelStoreUnavailable,
)
from backend.core.helper import Helper
from backend.llm.library import Library, LocalModel

logger = logging.getLogger(__name__)

_WORDS = Words(
    absent=ModelStoreUnavailable, silent=ModelStoreUnavailable, wrong_phase=ModelStoreBusy, refused=ModelRefused
)

type Fit = Literal["fits", "tight", "too large"]


class Tasks(BaseModel):
    """How a model did when it was tried: how many tasks it was given, how many answers had the form that was asked for,
    and how many of them said what was wanted."""

    asked: int
    kept: int
    right: int


class Model(BaseModel):
    file: str
    name: str
    size_bytes: int
    context_length: int | None
    sha256: str | None
    added_at: int
    fit: Fit | None
    message: str
    tasks: Tasks | None  # None until it has had all of them


class Importing(BaseModel):
    """How far it is with the model that is being brought in, or how the last one ended."""

    phase: Literal["idle", "copying", "done", "failed", "stopped"]
    name: str
    file: str
    size_bytes: int
    copied_bytes: int
    compared: bool
    reason: str | None
    message: str


class Models(BaseModel):
    models: list[Model]
    importing: Importing | None  # None while the store does not answer: the models can still be shown


class ModelOnDisc(BaseModel):
    path: str
    size_bytes: int
    name: str
    checksum: bool
    reason: str | None
    message: str
    fit: Fit | None


class Disc(BaseModel):
    drive: str
    label: str
    reason: str | None
    message: str
    models: list[ModelOnDisc]
    more: int


class Discs(BaseModel):
    discs: list[Disc]


class Empty(BaseModel):
    pass


class StartImport(BaseModel):
    """Which file, as it was shown. What it may be is decided by the store, in one place."""

    model_config = ConfigDict(extra="forbid")

    drive: str = Field(min_length=1, max_length=16)
    path: str = Field(min_length=1, max_length=1024)
    size_bytes: int = Field(ge=0)


def models_router(helper: Helper, library: Library) -> APIRouter:
    router = APIRouter(prefix="/v1/models", dependencies=[Depends(no_store)])
    calls = HelperCalls(helper, "model store", _WORDS)

    # Plain `def` endpoints: they wait for a socket, the disk and the database, so FastAPI runs them in worker threads.
    @router.get("", response_model=Models)
    def models() -> Models:
        try:
            importing = calls.ask("state", Importing)
        except AppError:  # it is in the log
            importing = None
        try:
            found = library.models()
        except sqlite3.Error as error:
            logger.error("the models could not be listed: database unreadable (%s)", error)
            raise DatabaseUnavailable from error
        except OSError as error:
            logger.error("the models could not be listed: %s", error.strerror)
            raise ModelStoreUnavailable from error
        return Models(models=[_shown(model) for model in found], importing=importing)

    @router.get("/discs", response_model=Discs)
    def discs() -> Discs:
        return calls.ask("discs", Discs)

    @router.post("/import", status_code=202, response_model=Importing)
    def bring_in(request: StartImport) -> Importing:
        return calls.ask("import", Importing, **request.model_dump())

    @router.delete("/import", response_model=Importing)
    def stop() -> Importing:
        return calls.ask("cancel", Importing)

    @router.delete("/{file}", response_model=Empty)
    def delete(file: str) -> Empty:
        return calls.ask("delete", Empty, file=file)

    return router


def _shown(model: LocalModel) -> Model:
    facts = asdict(model)
    tried = facts.pop("tried")
    return Model(**facts, tasks=Tasks(**tried) if model.tried.is_complete else None)

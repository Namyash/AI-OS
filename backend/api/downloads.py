"""The routes for fetching a model from huggingface.co: searching, looking into a repository, one download at a time.

Another service does it, as an account that may (``model_runtime/downloads``); how it is asked: ``helper_calls.py``. To
ask it anything opens the firewall for it. So the routes that do are only called when a person has pressed a button that
says so, and those that need not ask it do not. What becomes of a finished download is in ``backend/llm/downloads.py``.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.api.helper_calls import HelperCalls, Words, no_store
from backend.core.errors import DownloadBusy, DownloadRefused, DownloadUnavailable
from backend.core.helper import Helper
from backend.llm.downloads import Downloads

_WORDS = Words(
    absent=DownloadUnavailable, silent=DownloadUnavailable, wrong_phase=DownloadBusy, refused=DownloadRefused
)


class Repository(BaseModel):
    id: str
    licence: str | None
    downloads: int
    gated: bool


class Repositories(BaseModel):
    repositories: list[Repository]


class _File(BaseModel):
    file: str
    size_bytes: int
    sha256: str


class _Files(BaseModel):
    """As the service answers."""

    repository: str
    licence: str | None
    gated: bool
    revision: str
    files: list[_File]


class FileThere(_File):
    reason: str | None  # why it cannot be fetched
    message: str


class RepositoryFiles(_Files):
    files: list[FileThere]  # type: ignore[assignment] # the same files, each with what we have to say about it


class Download(BaseModel):
    """How far the last download is, or how it ended."""

    phase: Literal["idle", "downloading", "received", "failed", "stopped"]
    repository: str
    file: str
    size_bytes: int
    received_bytes: int
    reason: str | None
    message: str
    path: str | None


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid")

    words: str = Field(max_length=100)


class LookInto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository: str = Field(min_length=1, max_length=200)


class StartDownload(BaseModel):
    """Which file, exactly as it was shown. What it may be is decided by the service, in one place."""

    model_config = ConfigDict(extra="forbid")

    repository: str = Field(min_length=1, max_length=200)
    revision: str = Field(min_length=1, max_length=64)
    file: str = Field(min_length=1, max_length=500)
    size_bytes: int = Field(ge=1)
    sha256: str = Field(min_length=64, max_length=64)


def downloads_router(helper: Helper, downloads: Downloads) -> APIRouter:
    router = APIRouter(prefix="/v1/downloads", dependencies=[Depends(no_store)])
    calls = HelperCalls(helper, "download service", _WORDS)

    # Plain `def` endpoints: they wait for a socket and the disk, so FastAPI runs them in worker threads.
    @router.post("/search", response_model=Repositories)
    def search(request: Search) -> Repositories:
        return calls.ask("search", Repositories, words=request.words)

    @router.post("/files", response_model=RepositoryFiles)
    def files(request: LookInto) -> RepositoryFiles:
        found = calls.ask("files", _Files, repository=request.repository)
        judged = []
        for file in found.files:
            reason, message = downloads.judge(file.file, file.size_bytes)
            judged.append(FileThere(**file.model_dump(), reason=reason, message=message))
        return RepositoryFiles(**{**found.model_dump(), "files": judged})

    @router.post("", status_code=202, response_model=Download)
    def start(request: StartDownload) -> Download:
        reason, message = downloads.judge(request.file, request.size_bytes)
        if reason is not None:
            raise DownloadRefused(reason, message)
        return calls.ask("start", Download, **request.model_dump())

    @router.get("", response_model=Download)
    def state() -> Download:
        return Download(**asdict(downloads.state()))

    @router.delete("", response_model=Download)
    def stop() -> Download:
        return calls.ask("cancel", Download) if downloads.has_something_to_stop() else state()

    return router

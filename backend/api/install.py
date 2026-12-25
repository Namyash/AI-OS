"""The install wizard's endpoints: thin relays to the install helper, which does the work as root.

The backend is unprivileged and the helper is not: every route here forwards one closed operation and validates the
answer's shape before passing it on (the helper is a trusted local service, but a reply that does not match is a fault,
not data to forward). The routes sit behind the same guard as every other path; unsafe methods therefore already need a
same-origin ``Origin`` when they come from a browser session.

Secrets: the passphrase is registered with log redaction for the length of the call that carries it and kept nowhere;
the recovery key is registered when it is handed out and released when the user confirms it. Responses are never cached.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from secrets import token_hex
from typing import Any, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.core.errors import (
    AppError,
    InstallHelperUnavailable,
    InstallRefused,
    InstallUnavailable,
    InstallWrongPhase,
    ValidationFailed,
)
from backend.core.install_helper import HelperAbsent, HelperRefusal, HelperUnreachable, InstallHelper
from backend.core.logging import MIN_SECRET_LENGTH, register_secret, unregister_secret

logger = logging.getLogger(__name__)

_RECOVERY_KEY_OWNER = "install-recovery-key"


class Rules(BaseModel):
    min_passphrase_length: int
    max_passphrase_length: int


class Defaults(BaseModel):
    hostname: str


class Progress(BaseModel):
    name: str
    state: Literal["pending", "running", "done", "failed"]
    detail: str


class InstallState(BaseModel):
    available: Literal[True] = True
    phase: Literal["idle", "running", "succeeded", "failed"]
    progress: list[Progress]
    error: str
    recovery_key: Literal["none", "pending", "acknowledged"]
    rules: Rules
    defaults: Defaults


class NotAvailable(BaseModel):
    available: Literal[False] = False


class Disk(BaseModel):
    name: str
    size_bytes: int
    model: str
    removable: bool
    eligible: bool
    reason: str | None
    detail: str | None


class Disks(BaseModel):
    disks: list[Disk]


class RecoveryKey(BaseModel):
    # An empty or tiny "key" is not one, and could not be masked in the logs either.
    recovery_key: str = Field(min_length=MIN_SECRET_LENGTH)


class Empty(BaseModel):
    pass


class StartInstall(BaseModel):
    """What the wizard sends. Sizes are bounds against absurd input; the rules for names and passphrases are the
    installer's own and are applied by the helper, in one place."""

    model_config = ConfigDict(extra="forbid")

    disk: str = Field(min_length=1, max_length=32)
    size_bytes: int = Field(gt=0)
    confirm_name: str = Field(max_length=64)
    username: str = Field(max_length=64)
    hostname: str = Field(max_length=64)
    passphrase: str = Field(max_length=2048, repr=False)


async def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


@contextmanager
def _masked_in_logs(passphrase: str) -> Iterator[None]:
    """Mask ``passphrase`` in every log line while the call that carries it runs.

    The registration has a handle of its own, so two calls at once cannot end each other's masking. A passphrase too
    short to be registered is refused by the helper anyway.
    """
    if len(passphrase) < MIN_SECRET_LENGTH:
        yield
        return
    owner = f"install-passphrase-{token_hex(8)}"
    register_secret(passphrase, owner=owner)
    try:
        yield
    finally:
        unregister_secret(owner)


def _call(helper: InstallHelper, op: str, **fields: object) -> dict[str, Any]:
    """The helper's result, or the application error that says why there is none."""
    try:
        return helper.call(op, **fields)
    except HelperAbsent:
        raise InstallUnavailable from None
    except HelperUnreachable:
        logger.error("the install helper did not answer properly", extra={"operation": op})
        raise InstallHelperUnavailable from None
    except HelperRefusal as refusal:
        raise _application_error(op, refusal) from None


def _shaped[Reply: BaseModel](model: type[Reply], result: dict[str, Any], op: str) -> Reply:
    """``result`` as ``model``; an answer of the wrong shape is a fault of the helper, never forwarded."""
    try:
        return model.model_validate(result)
    except ValidationError:
        logger.error("the install helper answered with an unexpected shape", extra={"operation": op})
        raise InstallHelperUnavailable from None


def _application_error(op: str, refusal: HelperRefusal) -> AppError:
    if refusal.code == "refused":
        return InstallRefused(refusal.reason or "refused", refusal.message)
    if refusal.code == "unavailable":
        return InstallRefused("unavailable", refusal.message)
    if refusal.code == "wrong-phase":
        return InstallWrongPhase()
    if refusal.code == "bad-request":
        logger.error("the install helper rejected a request the backend built", extra={"operation": op})
        return ValidationFailed()
    logger.error("the install helper failed", extra={"operation": op, "code": refusal.code})
    return InstallHelperUnavailable()


def install_router(helper: InstallHelper) -> APIRouter:
    router = APIRouter(prefix="/v1/install", dependencies=[Depends(_no_store)])

    # Plain `def` endpoints: each waits on a socket, so FastAPI runs them in worker threads and the loop stays free.
    @router.get("/state", response_model=InstallState | NotAvailable)
    def state() -> InstallState | NotAvailable:
        try:
            return _shaped(InstallState, _call(helper, "state"), "state")
        except InstallUnavailable:
            return NotAvailable()

    @router.get("/disks", response_model=Disks)
    def disks() -> Disks:
        return _shaped(Disks, _call(helper, "disks"), "disks")

    @router.post("", status_code=202, response_model=InstallState)
    def start(request: StartInstall) -> InstallState:
        with _masked_in_logs(request.passphrase):
            return _shaped(InstallState, _call(helper, "start", **request.model_dump()), "start")

    @router.post("/recovery-key", response_model=RecoveryKey)
    def recovery_key() -> RecoveryKey:
        key = _shaped(RecoveryKey, _call(helper, "recovery-key"), "recovery-key")
        register_secret(key.recovery_key, owner=_RECOVERY_KEY_OWNER)  # masked in any log line from now on
        return key

    @router.post("/acknowledge", response_model=InstallState)
    def acknowledge() -> InstallState:
        result = _shaped(InstallState, _call(helper, "acknowledge"), "acknowledge")
        unregister_secret(_RECOVERY_KEY_OWNER)
        return result

    @router.post("/reboot", status_code=202, response_model=Empty)
    def reboot() -> Empty:
        _call(helper, "reboot")
        return Empty()

    return router

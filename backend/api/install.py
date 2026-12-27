"""The install wizard's endpoints: thin relays to the install helper, which does the work as root.

How a helper is asked: ``backend/api/helper_calls.py``. The routes sit behind the same guard as every other path; unsafe
methods therefore already need a same-origin ``Origin`` when they come from a browser session.

Secrets: the passphrase is registered with log redaction for the length of the call that carries it and kept nowhere;
the recovery key is registered when it is handed out and released when the user confirms it. Responses are never cached.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from secrets import token_hex
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.api.helper_calls import HelperCalls, Words, no_store
from backend.core.errors import InstallHelperUnavailable, InstallRefused, InstallUnavailable, InstallWrongPhase
from backend.core.helper import Helper
from backend.core.logging import MIN_SECRET_LENGTH, register_secret, unregister_secret

_RECOVERY_KEY_OWNER = "install-recovery-key"
_WORDS = Words(
    absent=InstallUnavailable, silent=InstallHelperUnavailable, wrong_phase=InstallWrongPhase, refused=InstallRefused
)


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


def install_router(helper: Helper) -> APIRouter:
    router = APIRouter(prefix="/v1/install", dependencies=[Depends(no_store)])
    calls = HelperCalls(helper, "install helper", _WORDS)

    # Plain `def` endpoints: each waits on a socket, so FastAPI runs them in worker threads and the loop stays free.
    @router.get("/state", response_model=InstallState | NotAvailable)
    def state() -> InstallState | NotAvailable:
        try:
            return calls.ask("state", InstallState)
        except InstallUnavailable:
            return NotAvailable()

    @router.get("/disks", response_model=Disks)
    def disks() -> Disks:
        return calls.ask("disks", Disks)

    @router.post("", status_code=202, response_model=InstallState)
    def start(request: StartInstall) -> InstallState:
        with _masked_in_logs(request.passphrase):
            return calls.ask("start", InstallState, **request.model_dump())

    @router.post("/recovery-key", response_model=RecoveryKey)
    def recovery_key() -> RecoveryKey:
        key = calls.ask("recovery-key", RecoveryKey)
        register_secret(key.recovery_key, owner=_RECOVERY_KEY_OWNER)  # masked in any log line from now on
        return key

    @router.post("/acknowledge", response_model=InstallState)
    def acknowledge() -> InstallState:
        result = calls.ask("acknowledge", InstallState)
        unregister_secret(_RECOVERY_KEY_OWNER)
        return result

    @router.post("/reboot", status_code=202, response_model=Empty)
    def reboot() -> Empty:
        return calls.ask("reboot", Empty)

    return router

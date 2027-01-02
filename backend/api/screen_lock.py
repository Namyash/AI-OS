"""Routes for M2.8 screen lock: status, PIN setup/change/disable, idle timeout, lock, and unlock."""

from __future__ import annotations

import logging
import sqlite3

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.api.helper_calls import no_store
from backend.core.errors import DatabaseUnavailable, LockRefused
from backend.security.screen_lock import LockError, ScreenLock, ScreenLockStatus

logger = logging.getLogger(__name__)


class LockStatusReply(BaseModel):
    enabled: bool
    locked: bool
    idle_minutes: int
    retry_after_seconds: int


class SetPinRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pin: str = Field(min_length=1, max_length=32)
    current_pin: str | None = Field(default=None, max_length=32)
    idle_minutes: int | None = None


class IdleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idle_minutes: int


class PinRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pin: str = Field(min_length=1, max_length=32)


class DisableRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_pin: str = Field(min_length=1, max_length=32)


def _reply(status: ScreenLockStatus) -> LockStatusReply:
    return LockStatusReply(
        enabled=status.enabled,
        locked=status.locked,
        idle_minutes=status.idle_minutes,
        retry_after_seconds=status.retry_after_seconds,
    )


def screen_lock_router(screen_lock: ScreenLock) -> APIRouter:
    router = APIRouter(prefix="/v1/lock", dependencies=[Depends(no_store)])

    @router.get("", response_model=LockStatusReply)
    def get_status() -> LockStatusReply:
        try:
            return _reply(screen_lock.status())
        except sqlite3.Error as error:
            logger.error("screen lock status unreadable (%s)", error)
            raise DatabaseUnavailable from error

    @router.post("/pin", response_model=LockStatusReply)
    def set_pin(request: SetPinRequest) -> LockStatusReply:
        try:
            status = screen_lock.set_pin(
                request.pin,
                current_pin=request.current_pin,
                idle_minutes=request.idle_minutes,
            )
            logger.info("screen lock pin updated", extra={"idle_minutes": status.idle_minutes})
            return _reply(status)
        except LockError as error:
            logger.warning("screen lock pin change refused", extra={"reason": error.reason})
            raise LockRefused(error.reason, error.detail) from error
        except sqlite3.Error as error:
            logger.error("screen lock pin update failed (%s)", error)
            raise DatabaseUnavailable from error

    @router.post("/idle", response_model=LockStatusReply)
    def set_idle(request: IdleRequest) -> LockStatusReply:
        try:
            return _reply(screen_lock.set_idle_minutes(request.idle_minutes))
        except LockError as error:
            raise LockRefused(error.reason, error.detail) from error
        except sqlite3.Error as error:
            logger.error("screen lock idle update failed (%s)", error)
            raise DatabaseUnavailable from error

    @router.post("/disable", response_model=LockStatusReply)
    def disable(request: DisableRequest) -> LockStatusReply:
        try:
            status = screen_lock.disable(request.current_pin)
            logger.info("screen lock disabled")
            return _reply(status)
        except LockError as error:
            logger.warning("screen lock disable refused", extra={"reason": error.reason})
            raise LockRefused(error.reason, error.detail) from error
        except sqlite3.Error as error:
            logger.error("screen lock disable failed (%s)", error)
            raise DatabaseUnavailable from error

    @router.post("", response_model=LockStatusReply)
    def lock() -> LockStatusReply:
        try:
            status = screen_lock.lock()
            logger.info("screen locked")
            return _reply(status)
        except LockError as error:
            raise LockRefused(error.reason, error.detail) from error
        except sqlite3.Error as error:
            logger.error("screen lock failed (%s)", error)
            raise DatabaseUnavailable from error

    @router.post("/unlock", response_model=LockStatusReply)
    def unlock(request: PinRequest) -> LockStatusReply:
        try:
            status = screen_lock.unlock(request.pin)
            logger.info("screen unlocked")
            return _reply(status)
        except LockError as error:
            logger.warning("screen unlock refused", extra={"reason": error.reason})
            raise LockRefused(error.reason, error.detail) from error
        except sqlite3.Error as error:
            logger.error("screen unlock failed (%s)", error)
            raise DatabaseUnavailable from error

    return router

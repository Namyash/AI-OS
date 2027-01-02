"""Screen lock: a short numeric PIN that locks an already-unlocked session."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.database import migrate

SETTING_KEY = "screen_lock"
MIN_PIN_LENGTH = 4
MAX_PIN_LENGTH = 12
DEFAULT_IDLE_MINUTES = 15
MIN_IDLE_MINUTES = 0
MAX_IDLE_MINUTES = 120

_PIN_PATTERN = re.compile(rf"^[0-9]{{{MIN_PIN_LENGTH},{MAX_PIN_LENGTH}}}$")
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_SALT_BYTES = 16

# After 3 wrong attempts: 30 s, then 60 s, 120 s, capped at 300 s.
_FREE_ATTEMPTS = 2
_BASE_WAIT_SECONDS = 30
_MAX_WAIT_SECONDS = 300


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _hash_pin(pin: str, salt: bytes) -> str:
    digest = hashlib.scrypt(
        pin.encode("ascii"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return digest.hex()


def _wait_seconds_for(failed_attempts: int) -> int:
    if failed_attempts <= _FREE_ATTEMPTS:
        return 0
    exponent = failed_attempts - _FREE_ATTEMPTS - 1
    return int(min(_MAX_WAIT_SECONDS, _BASE_WAIT_SECONDS * (2**exponent)))


class LockError(Exception):
    """A screen lock request was refused with a stable reason code and safe message."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True, slots=True)
class ScreenLockStatus:
    enabled: bool
    locked: bool
    idle_minutes: int
    retry_after_seconds: int = 0


@dataclass(frozen=True, slots=True)
class _StoredState:
    enabled: bool = False
    pin_salt: str | None = None
    pin_hash: str | None = None
    idle_minutes: int = DEFAULT_IDLE_MINUTES
    locked: bool = False
    failed_attempts: int = 0
    locked_until: int | None = None

    def to_json(self) -> str:
        return json.dumps(
            {
                "enabled": self.enabled,
                "pin_salt": self.pin_salt,
                "pin_hash": self.pin_hash,
                "idle_minutes": self.idle_minutes,
                "locked": self.locked,
                "failed_attempts": self.failed_attempts,
                "locked_until": self.locked_until,
            },
            sort_keys=True,
            separators=(",", ":"),
        )

    @classmethod
    def from_json(cls, raw: str) -> _StoredState:
        data: Any = json.loads(raw)
        if not isinstance(data, dict):
            return cls()
        enabled = bool(data.get("enabled", False))
        pin_salt = data.get("pin_salt") if isinstance(data.get("pin_salt"), str) else None
        pin_hash = data.get("pin_hash") if isinstance(data.get("pin_hash"), str) else None
        idle = data.get("idle_minutes", DEFAULT_IDLE_MINUTES)
        if not isinstance(idle, int) or isinstance(idle, bool) or not (MIN_IDLE_MINUTES <= idle <= MAX_IDLE_MINUTES):
            idle = DEFAULT_IDLE_MINUTES
        locked = bool(data.get("locked", False)) if enabled and pin_salt and pin_hash else False
        failed = data.get("failed_attempts", 0)
        if not isinstance(failed, int) or isinstance(failed, bool) or failed < 0:
            failed = 0
        until = data.get("locked_until")
        if not isinstance(until, int) or isinstance(until, bool):
            until = None
        return cls(
            enabled=enabled and bool(pin_salt) and bool(pin_hash),
            pin_salt=pin_salt,
            pin_hash=pin_hash,
            idle_minutes=idle,
            locked=locked,
            failed_attempts=failed,
            locked_until=until,
        )


def validate_pin(pin: str) -> None:
    if not isinstance(pin, str) or not _PIN_PATTERN.fullmatch(pin):
        raise LockError(
            "invalid-pin",
            f"The PIN must be {MIN_PIN_LENGTH} to {MAX_PIN_LENGTH} digits.",
        )


def validate_idle_minutes(minutes: int) -> None:
    if (
        not isinstance(minutes, int)
        or isinstance(minutes, bool)
        or not (MIN_IDLE_MINUTES <= minutes <= MAX_IDLE_MINUTES)
    ):
        raise LockError(
            "invalid-idle",
            f"Auto-lock time must be between {MIN_IDLE_MINUTES} and {MAX_IDLE_MINUTES} minutes.",
        )


class ScreenLock:
    """Persistent screen lock backed by ``app_settings``."""

    def __init__(self, database: Path, *, clock: Callable[[], int] = _now_ms) -> None:
        self._database = database
        self._clock = clock
        self._guard = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        return migrate.connect(self._database)

    def _read_state(self, conn: sqlite3.Connection) -> _StoredState:
        row = conn.execute(
            "SELECT value_json FROM app_settings WHERE user_id IS NULL AND key = ?",
            (SETTING_KEY,),
        ).fetchone()
        if row is None:
            return _StoredState()
        return _StoredState.from_json(str(row[0]))

    def _write_state(self, conn: sqlite3.Connection, state: _StoredState) -> None:
        now = self._clock()
        payload = state.to_json()
        existing = conn.execute(
            "SELECT id FROM app_settings WHERE user_id IS NULL AND key = ?",
            (SETTING_KEY,),
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO app_settings (user_id, key, value_json, updated_at) VALUES (NULL, ?, ?, ?)",
                (SETTING_KEY, payload, now),
            )
        else:
            conn.execute(
                "UPDATE app_settings SET value_json = ?, updated_at = ? WHERE id = ?",
                (payload, now, int(existing[0])),
            )

    def _retry_after(self, state: _StoredState, now_ms: int) -> int:
        if state.locked_until is None or state.locked_until <= now_ms:
            return 0
        return math.ceil((state.locked_until - now_ms) / 1000)

    def _to_status(self, state: _StoredState) -> ScreenLockStatus:
        return ScreenLockStatus(
            enabled=state.enabled,
            locked=state.locked,
            idle_minutes=state.idle_minutes,
            retry_after_seconds=self._retry_after(state, self._clock()),
        )

    def _verify_or_penalize(self, conn: sqlite3.Connection, state: _StoredState, presented: str) -> _StoredState:
        now = self._clock()
        wait = self._retry_after(state, now)
        if wait > 0:
            raise LockError("wait", f"Too many wrong PINs. Wait {wait} seconds and try again.")
        expected = state.pin_hash or ""
        salt_hex = state.pin_salt or ""
        matched = False
        if _PIN_PATTERN.fullmatch(presented) and salt_hex and expected:
            try:
                candidate = _hash_pin(presented, bytes.fromhex(salt_hex))
                matched = hmac.compare_digest(candidate, expected)
            except ValueError:
                matched = False
        if matched:
            return _StoredState(
                enabled=state.enabled,
                pin_salt=state.pin_salt,
                pin_hash=state.pin_hash,
                idle_minutes=state.idle_minutes,
                locked=state.locked,
                failed_attempts=0,
                locked_until=None,
            )
        failed = state.failed_attempts + 1
        penalty = _wait_seconds_for(failed)
        locked_until = now + penalty * 1000 if penalty > 0 else None
        updated = _StoredState(
            enabled=state.enabled,
            pin_salt=state.pin_salt,
            pin_hash=state.pin_hash,
            idle_minutes=state.idle_minutes,
            locked=state.locked,
            failed_attempts=failed,
            locked_until=locked_until,
        )
        self._write_state(conn, updated)
        conn.commit()
        if penalty > 0:
            raise LockError("wait", f"Wrong PIN. Wait {penalty} seconds and try again.")
        raise LockError("wrong-pin", "That PIN is not right.")

    def status(self) -> ScreenLockStatus:
        with self._guard:
            conn = self._connect()
            try:
                return self._to_status(self._read_state(conn))
            finally:
                conn.close()

    def is_locked(self) -> bool:
        try:
            return self.status().locked
        except sqlite3.Error:
            # Before the database is migrated on first boot, the screen cannot be locked yet.
            return False

    def set_pin(
        self,
        new_pin: str,
        *,
        current_pin: str | None = None,
        idle_minutes: int | None = None,
    ) -> ScreenLockStatus:
        validate_pin(new_pin)
        if idle_minutes is not None:
            validate_idle_minutes(idle_minutes)
        with self._guard:
            conn = self._connect()
            try:
                state = self._read_state(conn)
                if state.enabled:
                    if current_pin is None:
                        raise LockError("current-pin-required", "Type the current PIN to change it.")
                    state = self._verify_or_penalize(conn, state, current_pin)
                salt = secrets.token_bytes(_SALT_BYTES)
                updated = _StoredState(
                    enabled=True,
                    pin_salt=salt.hex(),
                    pin_hash=_hash_pin(new_pin, salt),
                    idle_minutes=state.idle_minutes if idle_minutes is None else idle_minutes,
                    locked=False,
                    failed_attempts=0,
                    locked_until=None,
                )
                self._write_state(conn, updated)
                conn.commit()
                return self._to_status(updated)
            finally:
                conn.close()

    def set_idle_minutes(self, minutes: int) -> ScreenLockStatus:
        validate_idle_minutes(minutes)
        with self._guard:
            conn = self._connect()
            try:
                state = self._read_state(conn)
                updated = _StoredState(
                    enabled=state.enabled,
                    pin_salt=state.pin_salt,
                    pin_hash=state.pin_hash,
                    idle_minutes=minutes,
                    locked=state.locked,
                    failed_attempts=state.failed_attempts,
                    locked_until=state.locked_until,
                )
                self._write_state(conn, updated)
                conn.commit()
                return self._to_status(updated)
            finally:
                conn.close()

    def disable(self, current_pin: str) -> ScreenLockStatus:
        with self._guard:
            conn = self._connect()
            try:
                state = self._read_state(conn)
                if not state.enabled:
                    return self._to_status(state)
                self._verify_or_penalize(conn, state, current_pin)
                updated = _StoredState(idle_minutes=state.idle_minutes)
                self._write_state(conn, updated)
                conn.commit()
                return self._to_status(updated)
            finally:
                conn.close()

    def lock(self) -> ScreenLockStatus:
        with self._guard:
            conn = self._connect()
            try:
                state = self._read_state(conn)
                if not state.enabled:
                    raise LockError("no-pin", "Set a PIN before locking the screen.")
                updated = _StoredState(
                    enabled=True,
                    pin_salt=state.pin_salt,
                    pin_hash=state.pin_hash,
                    idle_minutes=state.idle_minutes,
                    locked=True,
                    failed_attempts=state.failed_attempts,
                    locked_until=state.locked_until,
                )
                self._write_state(conn, updated)
                conn.commit()
                return self._to_status(updated)
            finally:
                conn.close()

    def unlock(self, pin: str) -> ScreenLockStatus:
        with self._guard:
            conn = self._connect()
            try:
                state = self._read_state(conn)
                if not state.enabled or not state.locked:
                    return self._to_status(state)
                verified = self._verify_or_penalize(conn, state, pin)
                updated = _StoredState(
                    enabled=True,
                    pin_salt=verified.pin_salt,
                    pin_hash=verified.pin_hash,
                    idle_minutes=verified.idle_minutes,
                    locked=False,
                    failed_attempts=0,
                    locked_until=None,
                )
                self._write_state(conn, updated)
                conn.commit()
                return self._to_status(updated)
            finally:
                conn.close()

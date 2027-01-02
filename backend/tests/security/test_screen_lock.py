"""Unit tests for M2.8 screen lock (scrypt hashing, persistence, idle rules, stepped backoff)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from backend.database import migrate
from backend.security.screen_lock import (
    DEFAULT_IDLE_MINUTES,
    SETTING_KEY,
    LockError,
    ScreenLock,
)


def _make_db(tmp_path: Path) -> Path:
    db = tmp_path / "pai.sqlite3"
    conn = migrate.connect(db)
    migrate.apply_migrations(conn)
    conn.close()
    return db


class FakeClock:
    def __init__(self, start_ms: int = 1_000_000) -> None:
        self.now = start_ms

    def __call__(self) -> int:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += seconds * 1000


def test_starts_disabled_and_unlocked(tmp_path: Path) -> None:
    lock = ScreenLock(_make_db(tmp_path))
    status = lock.status()
    assert status.enabled is False
    assert status.locked is False
    assert status.idle_minutes == DEFAULT_IDLE_MINUTES
    assert status.retry_after_seconds == 0
    with pytest.raises(LockError) as exc:
        lock.lock()
    assert exc.value.reason == "no-pin"


@pytest.mark.parametrize("bad_pin", ["", "12", "123", "1234567890123", "12ab", "12 34", "abcd"])
def test_rejects_invalid_pin(tmp_path: Path, bad_pin: str) -> None:
    lock = ScreenLock(_make_db(tmp_path))
    with pytest.raises(LockError) as exc:
        lock.set_pin(bad_pin)
    assert exc.value.reason == "invalid-pin"


@pytest.mark.parametrize("bad_minutes", [-1, 121, 9999])
def test_rejects_invalid_idle_minutes(tmp_path: Path, bad_minutes: int) -> None:
    lock = ScreenLock(_make_db(tmp_path))
    with pytest.raises(LockError) as exc:
        lock.set_idle_minutes(bad_minutes)
    assert exc.value.reason == "invalid-idle"


def test_pin_is_stored_hashed_and_salted_never_plaintext(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    lock = ScreenLock(db)
    lock.set_pin("2580")

    conn = sqlite3.connect(db)
    raw = str(conn.execute("SELECT value_json FROM app_settings WHERE key = ?", (SETTING_KEY,)).fetchone()[0])
    conn.close()
    assert "2580" not in raw
    stored = json.loads(raw)
    assert stored["enabled"] is True
    assert stored["pin_salt"]
    assert stored["pin_hash"]
    assert stored["pin_hash"] != "2580"


def test_lock_persists_across_instances_and_unlocks_with_right_pin(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    first = ScreenLock(db)
    first.set_pin("123456", idle_minutes=5)
    locked = first.lock()
    assert locked.locked is True
    assert locked.idle_minutes == 5

    # Simulate backend restart with a brand new ScreenLock instance.
    restarted = ScreenLock(db)
    assert restarted.is_locked() is True
    unlocked = restarted.unlock("123456")
    assert unlocked.locked is False
    assert restarted.is_locked() is False


def test_wrong_pin_applies_stepped_backoff_and_resets_on_success(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    clock = FakeClock()
    lock = ScreenLock(db, clock=clock)
    lock.set_pin("4321")
    lock.lock()

    for _ in range(2):
        with pytest.raises(LockError) as exc:
            lock.unlock("0000")
        assert exc.value.reason == "wrong-pin"

    # 3rd wrong attempt triggers 30 s wait
    with pytest.raises(LockError) as exc:
        lock.unlock("0000")
    assert exc.value.reason == "wait"
    assert lock.status().retry_after_seconds == 30

    # Even the right PIN is refused while waiting
    clock.advance(10)
    with pytest.raises(LockError) as exc:
        lock.unlock("4321")
    assert exc.value.reason == "wait"
    assert lock.status().retry_after_seconds == 20

    # 4th wrong attempt after waiting triggers 60 s wait
    clock.advance(20)
    with pytest.raises(LockError) as exc:
        lock.unlock("9999")
    assert exc.value.reason == "wait"
    assert lock.status().retry_after_seconds == 60

    # Success after wait resets counter
    clock.advance(60)
    assert lock.unlock("4321").locked is False
    assert lock.status().retry_after_seconds == 0


def test_changing_or_disabling_pin_requires_current_pin(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    lock = ScreenLock(db)
    lock.set_pin("1111")

    with pytest.raises(LockError) as exc:
        lock.set_pin("2222")
    assert exc.value.reason == "current-pin-required"

    with pytest.raises(LockError) as exc:
        lock.set_pin("2222", current_pin="9999")
    assert exc.value.reason == "wrong-pin"

    lock.set_pin("2222", current_pin="1111")
    lock.lock()
    with pytest.raises(LockError):
        lock.unlock("1111")
    assert lock.unlock("2222").locked is False

    with pytest.raises(LockError):
        lock.disable("1111")
    disabled = lock.disable("2222")
    assert disabled.enabled is False
    assert disabled.locked is False


def test_changing_idle_timeout_preserves_pin_and_lock(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    lock = ScreenLock(db)
    lock.set_pin("5678", idle_minutes=10)
    lock.lock()
    updated = lock.set_idle_minutes(0)
    assert updated.enabled is True
    assert updated.locked is True
    assert updated.idle_minutes == 0
    assert lock.unlock("5678").locked is False

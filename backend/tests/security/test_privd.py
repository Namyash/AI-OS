"""Adversarial and functional tests for pai-privd (M3.6)."""

from __future__ import annotations

import secrets
from typing import Any

import pytest

from privd.daemon import PrivdDispatcher, PrivdError, canonical_priv_hash, sign_ticket


def _make_privd():
    secret = secrets.token_bytes(32)
    now = [1_000_000]
    calls: list[tuple[str, ...]] = []
    installed: set[str] = set()

    def runner(cmd: tuple[str, ...]) -> tuple[int, str]:
        calls.append(cmd)
        if cmd[:2] == ("apt-get", "install"):
            installed.add(cmd[-1])
            return 0, "ok"
        if cmd[:2] == ("apt-get", "remove"):
            installed.discard(cmd[-1])
            return 0, "ok"
        if cmd == ("apt-get", "update"):
            return 0, "updated"
        if cmd[:2] == ("dpkg-query", "-W"):
            pkg = cmd[-1]
            return (0, "install ok installed") if pkg in installed else (1, "")
        if cmd[:2] == ("systemctl", "restart"):
            return 0, ""
        if cmd[:2] == ("systemctl", "is-active"):
            return 0, "active"
        return 1, "unknown"

    dispatcher = PrivdDispatcher(secret, runner, clock_ms=lambda: now[0])
    return secret, now, calls, dispatcher


def test_install_remove_update_and_restart_verify_state() -> None:
    secret, now, calls, dispatcher = _make_privd()

    def ticket(op: str, args: dict[str, Any], *, level: int = 3):
        return sign_ticket(
            secret,
            approval_id=secrets.token_hex(8),
            op=op,
            operation_hash=canonical_priv_hash(op, args),
            level=level,
            expires_at_ms=now[0] + 60_000,
        )

    res = dispatcher.dispatch("pkg.install", {"package": "curl"}, ticket("pkg.install", {"package": "curl"}))
    assert res.ok and res.verified and res.network_window_used

    res = dispatcher.dispatch("pkg.remove", {"package": "curl"}, ticket("pkg.remove", {"package": "curl"}))
    assert res.ok and res.verified

    res = dispatcher.dispatch("pkg.update", {}, ticket("pkg.update", {}))
    assert res.ok and res.verified and res.network_window_used

    res = dispatcher.dispatch(
        "service.restart",
        {"service": "pai-llm"},
        ticket("service.restart", {"service": "pai-llm"}),
    )
    assert res.ok and res.verified
    assert any(cmd[0] == "dpkg-query" for cmd in calls)
    assert any(cmd[:2] == ("systemctl", "is-active") for cmd in calls)


@pytest.mark.parametrize(
    ("op", "args"),
    [
        ("shell.exec", {"cmd": "id"}),
        ("pkg.install", {"package": "-y"}),
        ("pkg.install", {"package": "curl; rm -rf /"}),
        ("pkg.install", {"package": "curl", "extra": "x"}),
        ("pkg.remove", {"package": "$(whoami)"}),
        ("pkg.update", {"extra": 1}),
        ("service.restart", {"service": "sshd"}),
        ("service.restart", {"service": "pai-llm; reboot"}),
        (None, {}),
        ("pkg.install", "not-a-dict"),
    ],
)
def test_adversarial_inputs_rejected_before_running_anything(op: Any, args: Any) -> None:
    secret, now, calls, dispatcher = _make_privd()
    bogus = sign_ticket(
        secret,
        approval_id="a1",
        op="pkg.install",
        operation_hash=canonical_priv_hash("pkg.install", {"package": "curl"}),
        level=3,
        expires_at_ms=now[0] + 60_000,
    )
    with pytest.raises(PrivdError):
        dispatcher.dispatch(op, args, bogus)
    assert calls == []


def test_ticket_tampering_expiry_level_and_replay_rejected() -> None:
    secret, now, calls, dispatcher = _make_privd()
    args = {"package": "ripgrep"}
    good_hash = canonical_priv_hash("pkg.install", args)

    # Missing ticket
    with pytest.raises(PrivdError, match="required"):
        dispatcher.dispatch("pkg.install", args, None)

    # Wrong level
    low = sign_ticket(
        secret, approval_id="l1", op="pkg.install", operation_hash=good_hash, level=2, expires_at_ms=now[0] + 1000
    )
    with pytest.raises(PrivdError):
        dispatcher.dispatch("pkg.install", args, low)

    # Bad signature
    bad_sig = sign_ticket(
        b"x" * 32, approval_id="s1", op="pkg.install", operation_hash=good_hash, level=3, expires_at_ms=now[0] + 1000
    )
    with pytest.raises(PrivdError):
        dispatcher.dispatch("pkg.install", args, bad_sig)

    # Expired
    expired = sign_ticket(
        secret, approval_id="e1", op="pkg.install", operation_hash=good_hash, level=3, expires_at_ms=now[0]
    )
    with pytest.raises(PrivdError):
        dispatcher.dispatch("pkg.install", args, expired)

    # Hash mismatch
    other = sign_ticket(
        secret,
        approval_id="h1",
        op="pkg.install",
        operation_hash=canonical_priv_hash("pkg.install", {"package": "vim"}),
        level=3,
        expires_at_ms=now[0] + 60_000,
    )
    with pytest.raises(PrivdError):
        dispatcher.dispatch("pkg.install", args, other)

    assert calls == []

    # Valid once, then replay refused
    valid = sign_ticket(
        secret, approval_id="ok1", op="pkg.install", operation_hash=good_hash, level=3, expires_at_ms=now[0] + 60_000
    )
    assert dispatcher.dispatch("pkg.install", args, valid).ok is True
    count_after_first = len(calls)
    with pytest.raises(PrivdError):
        dispatcher.dispatch("pkg.install", args, valid)
    assert len(calls) == count_after_first

"""The state steps share: asking for something an earlier step should have made is an internal error, by name."""
# ruff: noqa: S106

from __future__ import annotations

import pytest

from installer.context import Partitions, ResourceStack, Uuids
from installer.errors import InstallerError
from installer.secret import Secret
from installer.tests.support import make_plan, scenario


@pytest.mark.parametrize(
    ("ask", "missing"),
    [
        (lambda ctx: ctx.require_target(), "target"),
        (lambda ctx: ctx.require_partitions(), "layout"),
        (lambda ctx: ctx.require_uuids(), "filesystems"),
        (lambda ctx: ctx.require_recovery_key(), "recovery key"),
    ],
)
def test_a_missing_prerequisite_is_named(ask, missing: str) -> None:
    with pytest.raises(InstallerError, match=f"internal error.*{missing}"):
        ask(scenario().engine.context)


def test_a_missing_passphrase_is_named_too() -> None:
    ctx = scenario().engine.context
    ctx.plan = make_plan(passphrase_source="stdin", passphrase=...)
    with pytest.raises(InstallerError, match="no passphrase"):
        ctx.require_passphrase()


def test_what_was_prepared_is_handed_back() -> None:
    ctx = scenario().engine.context
    ctx.partitions, ctx.uuids, ctx.recovery_key = (
        Partitions("a", "b", "c", "d"),
        Uuids("1", "2", "3", "4"),
        Secret("k" * 9),
    )
    assert ctx.require_partitions().root == "d" and ctx.require_uuids().esp_fs == "4"
    assert ctx.require_recovery_key() is ctx.recovery_key and ctx.require_passphrase() is ctx.plan.passphrase
    assert ctx.recovery_key and not Secret(""), (
        "an empty secret is falsy, so 'no key' can be asked without revealing one"
    )


def test_the_stack_releases_newest_first_and_keeps_what_failed_for_another_try() -> None:
    released: list[str] = []
    stubborn = {"tries": 0}

    def stuck_once() -> None:
        stubborn["tries"] += 1
        if stubborn["tries"] == 1:
            raise OSError("busy")
        released.append("stuck")

    stack = ResourceStack()
    stack.push("first", lambda: released.append("first"))
    stack.push("stuck", stuck_once)
    stack.push("last", lambda: released.append("last"))
    assert stack.unwind() == ["could not release stuck: busy"]
    assert released == ["last", "first"] and len(stack) == 1
    assert stack.unwind() == [] and released[-1] == "stuck" and len(stack) == 0

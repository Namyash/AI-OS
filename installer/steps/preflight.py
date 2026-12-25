"""Steps that only read: they decide whether the installation may start, before anything is destroyed."""

from __future__ import annotations

from installer.accounts import SystemFiles, require_free_name
from installer.context import InstallContext
from installer.target import GIB, resolve_target


def choose_target(ctx: InstallContext) -> str:
    """Resolve the disk named in the plan and apply the safety rules; the plan always names it, nothing is guessed."""
    ctx.target = resolve_target(ctx.plan.target, ctx.host)
    return f"{ctx.target.path}, {ctx.target.size_bytes / GIB:.1f} GiB"


def check_account(ctx: InstallContext) -> str:
    """The new account's name must be free in the system that is about to be copied (its layers are known by now)."""
    require_free_name(ctx.plan.username, SystemFiles(ctx.host, ctx.layers))
    return "the account name is free"

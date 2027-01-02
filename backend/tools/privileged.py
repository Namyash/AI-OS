"""Privileged package & service tools backed by ``pai-privd`` (M3.6)."""

from __future__ import annotations

from typing import cast

from pydantic import Field

from backend.tools.contract import (
    PermissionLevel,
    Preview,
    Tool,
    ToolContext,
    ToolInput,
    ToolOutput,
    Verification,
)
from privd.daemon import ALLOWED_SERVICES, PACKAGE_NAME_RE, PrivdResult


class PackageInput(ToolInput):
    package: str = Field(min_length=1, max_length=64, pattern=PACKAGE_NAME_RE.pattern)


class ServiceInput(ToolInput):
    service: str = Field(min_length=1, max_length=32)


class EmptyInput(ToolInput):
    pass


class PrivdToolOutput(ToolOutput):
    op: str
    ok: bool
    verified: bool
    detail: str
    network_window_used: bool


def _to_output(result: PrivdResult) -> PrivdToolOutput:
    return PrivdToolOutput(
        op=result.op,
        ok=result.ok,
        verified=result.verified,
        detail=result.detail,
        network_window_used=result.network_window_used,
    )


class _PackageInstallTool(Tool):
    name = "pkg.install"
    version = "1.0.0"
    capability = "pkg.manage"
    description = "Install a package from Debian's archive via pai-privd (always requires approval)."
    max_level: PermissionLevel = 3
    idempotent = True
    input_model = PackageInput
    output_model = PrivdToolOutput

    def __init__(self, call_fn) -> None:
        self._call = call_fn

    def level(self, args: ToolInput) -> PermissionLevel:
        return 3

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return cast(PackageInput, args).package

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        pkg = cast(PackageInput, args).package
        return Preview(
            summary=f"Install Debian package '{pkg}' (opens archive network only for this step)",
            targets=(pkg,),
            effects=("apt-get install", "temporary-network-window"),
            reversible=True,
            rollback_hint=f"Remove package '{pkg}' with pkg.remove.",
        )

    def execute(self, args: ToolInput, ctx: ToolContext) -> PrivdToolOutput:
        pkg = cast(PackageInput, args).package
        return _to_output(self._call("pkg.install", {"package": pkg}))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        out = cast(PrivdToolOutput, output)
        return Verification(ok=out.verified, detail=out.detail)


class _PackageRemoveTool(Tool):
    name = "pkg.remove"
    version = "1.0.0"
    capability = "pkg.manage"
    description = "Remove a package via pai-privd (always requires approval)."
    max_level: PermissionLevel = 3
    idempotent = True
    input_model = PackageInput
    output_model = PrivdToolOutput

    def __init__(self, call_fn) -> None:
        self._call = call_fn

    def level(self, args: ToolInput) -> PermissionLevel:
        return 3

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return cast(PackageInput, args).package

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        pkg = cast(PackageInput, args).package
        return Preview(
            summary=f"Remove Debian package '{pkg}'",
            targets=(pkg,),
            effects=("apt-get remove",),
            reversible=True,
            rollback_hint=f"Reinstall package '{pkg}' with pkg.install.",
        )

    def execute(self, args: ToolInput, ctx: ToolContext) -> PrivdToolOutput:
        pkg = cast(PackageInput, args).package
        return _to_output(self._call("pkg.remove", {"package": pkg}))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        out = cast(PrivdToolOutput, output)
        return Verification(ok=out.verified, detail=out.detail)


class _PackageUpdateTool(Tool):
    name = "pkg.update"
    version = "1.0.0"
    capability = "pkg.manage"
    description = "Refresh Debian's package list via pai-privd (always requires approval)."
    max_level: PermissionLevel = 3
    idempotent = True
    input_model = EmptyInput
    output_model = PrivdToolOutput

    def __init__(self, call_fn) -> None:
        self._call = call_fn

    def level(self, args: ToolInput) -> PermissionLevel:
        return 3

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return "apt"

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        return Preview(
            summary="Refresh Debian package index (opens archive network only for this step)",
            targets=("apt-index",),
            effects=("apt-get update", "temporary-network-window"),
            reversible=True,
        )

    def execute(self, args: ToolInput, ctx: ToolContext) -> PrivdToolOutput:
        return _to_output(self._call("pkg.update", {}))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        out = cast(PrivdToolOutput, output)
        return Verification(ok=out.verified, detail=out.detail)


class _ServiceRestartTool(Tool):
    name = "service.restart"
    version = "1.0.0"
    capability = "service.restart"
    description = f"Restart an allowlisted service ({', '.join(sorted(ALLOWED_SERVICES))}) via pai-privd."
    max_level: PermissionLevel = 3
    idempotent = True
    input_model = ServiceInput
    output_model = PrivdToolOutput

    def __init__(self, call_fn) -> None:
        self._call = call_fn

    def level(self, args: ToolInput) -> PermissionLevel:
        return 3

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return cast(ServiceInput, args).service

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        svc = cast(ServiceInput, args).service
        return Preview(
            summary=f"Restart service '{svc}'",
            targets=(svc,),
            effects=("systemctl restart",),
            reversible=True,
        )

    def execute(self, args: ToolInput, ctx: ToolContext) -> PrivdToolOutput:
        svc = cast(ServiceInput, args).service
        return _to_output(self._call("service.restart", {"service": svc}))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        out = cast(PrivdToolOutput, output)
        return Verification(ok=out.verified, detail=out.detail)


def privileged_tools(call_fn) -> tuple[Tool, ...]:
    return (
        _PackageInstallTool(call_fn),
        _PackageRemoveTool(call_fn),
        _PackageUpdateTool(call_fn),
        _ServiceRestartTool(call_fn),
    )

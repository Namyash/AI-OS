"""Level-1 read-only system information tools (M3.1)."""

from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path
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


class EmptyInput(ToolInput):
    pass


class MemoryOutput(ToolOutput):
    total_bytes: int | None
    available_bytes: int | None


def _read_proc_meminfo() -> tuple[int | None, int | None]:
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return None, None
    total = available = None
    try:
        for line in meminfo.read_text(encoding="ascii", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == "MemTotal:":
                total = int(parts[1]) * 1024
            elif len(parts) >= 2 and parts[0] == "MemAvailable:":
                available = int(parts[1]) * 1024
    except (OSError, ValueError):
        return None, None
    return total, available


class SystemMemoryTool(Tool):
    name = "sys.memory"
    version = "1.0.0"
    capability = "sys.read"
    description = "Show total and available system memory."
    max_level: PermissionLevel = 1
    idempotent = True
    input_model = EmptyInput
    output_model = MemoryOutput

    def level(self, args: ToolInput) -> PermissionLevel:
        return 1

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return "memory"

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        return Preview(summary="Read system memory usage", targets=("memory",), effects=("read-only",))

    def execute(self, args: ToolInput, ctx: ToolContext) -> MemoryOutput:
        total, available = _read_proc_meminfo()
        return MemoryOutput(total_bytes=total, available_bytes=available)

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        return Verification(ok=True, detail="System memory snapshot read.")


class ProcessorOutput(ToolOutput):
    logical_cores: int
    machine: str
    system: str


class SystemProcessorTool(Tool):
    name = "sys.processor"
    version = "1.0.0"
    capability = "sys.read"
    description = "Show CPU count and platform architecture."
    max_level: PermissionLevel = 1
    idempotent = True
    input_model = EmptyInput
    output_model = ProcessorOutput

    def level(self, args: ToolInput) -> PermissionLevel:
        return 1

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return "processor"

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        return Preview(summary="Read processor information", targets=("processor",), effects=("read-only",))

    def execute(self, args: ToolInput, ctx: ToolContext) -> ProcessorOutput:
        return ProcessorOutput(
            logical_cores=os.cpu_count() or 1,
            machine=platform.machine(),
            system=platform.system(),
        )

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        out = cast(ProcessorOutput, output)
        return Verification(ok=out.logical_cores >= 1, detail="Processor snapshot read.")


class DiskUsageEntry(ToolOutput):
    root: str
    total_bytes: int
    used_bytes: int
    free_bytes: int


class DiskOutput(ToolOutput):
    disks: tuple[DiskUsageEntry, ...]


class SystemDiskTool(Tool):
    name = "sys.disk"
    version = "1.0.0"
    capability = "sys.read"
    description = "Show disk space usage for the allowed folders."
    max_level: PermissionLevel = 1
    idempotent = True
    input_model = EmptyInput
    output_model = DiskOutput

    def level(self, args: ToolInput) -> PermissionLevel:
        return 1

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return "disk"

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        return Preview(summary="Read disk usage for allowed folders", targets=("disk",), effects=("read-only",))

    def execute(self, args: ToolInput, ctx: ToolContext) -> DiskOutput:
        entries: list[DiskUsageEntry] = []
        for root in ctx.allowed_roots:
            try:
                usage = shutil.disk_usage(root)
                entries.append(
                    DiskUsageEntry(
                        root=str(root),
                        total_bytes=usage.total,
                        used_bytes=usage.used,
                        free_bytes=usage.free,
                    )
                )
            except OSError:
                continue
        return DiskOutput(disks=tuple(entries))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        return Verification(ok=True, detail="Disk usage snapshot read.")


class ProcessesInput(ToolInput):
    limit: int = Field(default=50, ge=1, le=200)


class ProcessEntry(ToolOutput):
    pid: int
    name: str


class ProcessesOutput(ToolOutput):
    processes: tuple[ProcessEntry, ...]


class SystemProcessesTool(Tool):
    name = "sys.processes"
    version = "1.0.0"
    capability = "sys.read"
    description = "List running process ids and names visible to this service."
    max_level: PermissionLevel = 1
    idempotent = True
    input_model = ProcessesInput
    output_model = ProcessesOutput

    def level(self, args: ToolInput) -> PermissionLevel:
        return 1

    def scope(self, args: ToolInput, ctx: ToolContext) -> str:
        return "processes"

    def preview(self, args: ToolInput, ctx: ToolContext) -> Preview:
        return Preview(summary="List visible running processes", targets=("processes",), effects=("read-only",))

    def execute(self, args: ToolInput, ctx: ToolContext) -> ProcessesOutput:
        parsed = cast(ProcessesInput, args)
        proc = Path("/proc")
        if not proc.is_dir():
            return ProcessesOutput(processes=())
        found: list[ProcessEntry] = []
        try:
            for entry in sorted(proc.iterdir(), key=lambda p: p.name):
                if not entry.name.isdigit():
                    continue
                try:
                    name = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip()[:100]
                except OSError:
                    continue
                found.append(ProcessEntry(pid=int(entry.name), name=name))
                if len(found) >= parsed.limit:
                    break
        except OSError:
            return ProcessesOutput(processes=())
        return ProcessesOutput(processes=tuple(found))

    def verify(self, args: ToolInput, output: ToolOutput, ctx: ToolContext) -> Verification:
        return Verification(ok=True, detail="Process list snapshot read.")


def system_read_tools() -> tuple[Tool, ...]:
    return (
        SystemMemoryTool(),
        SystemProcessorTool(),
        SystemDiskTool(),
        SystemProcessesTool(),
    )

"""What this computer has for a model: free memory, a processor and its abilities, graphics cards.

Everything comes from /sys. The usual places, /proc/meminfo and /proc/cpuinfo, are hidden from the backend on purpose
(ProcSubset=pid in pai-backend.service), and /sys says the same.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

ENGINE_UNIT = "pai-llm.service"
# What can be had when it is needed: files the kernel remembers although nobody has them open, and its own notes.
_GIVEN_BACK = ("Active(file)", "Inactive(file)", "KReclaimable")
# The kernel never gives away its last piece. MemAvailable in /proc/meminfo leaves about this much out as well.
KERNEL_KEEPS = 256 * 1024**2

# The generations of 64-bit x86 processors as they are commonly counted, by the abilities each one added. The numbers
# are the kernel's (arch/x86/include/asm/cpufeatures.h): 32 times the word, plus the bit.
_ABILITIES = (
    # 2, about 2009: SSE3, SSSE3, SSE4.1, SSE4.2, POPCNT
    frozenset(4 * 32 + bit for bit in (0, 9, 19, 20, 23)),
    # 3, about 2013: FMA, AVX, F16C and BMI1, AVX2, BMI2
    frozenset([*(4 * 32 + bit for bit in (12, 28, 29)), *(9 * 32 + bit for bit in (3, 5, 8))]),
    # 4, about 2017: AVX-512 F, DQ, CD, BW, VL
    frozenset(9 * 32 + bit for bit in (16, 17, 28, 30, 31)),
)
# Without the third generation's abilities a model still runs, but several times slower.
FAST_GENERATION = 3

_DISPLAY_CLASS = "0x03"
_MAKERS = {
    "0x10de": "NVIDIA",
    "0x1002": "AMD",
    "0x8086": "Intel",
    # The ones a virtual machine shows. They draw a picture and cannot calculate.
    "0x15ad": "VMware",
    "0x80ee": "VirtualBox",
    "0x1234": "QEMU",
    "0x1af4": "virtio",
    "0x1414": "Hyper-V",
}


class MachineError(Exception):
    """This computer does not say what it has, or not in the way Linux does."""


@dataclass(frozen=True, slots=True)
class Machine:
    memory: int  # all of it, in bytes
    available: int  # what a model could have, if it were the only one
    processors: int
    generation: int  # of the processor, 1 to 4
    graphics: tuple[str, ...]  # who made the graphics cards


def _memory(sys: Path) -> tuple[int, int]:
    """(all, free or given back when needed). Large computers have their memory in several nodes."""
    total = free = 0
    for table in (sys / "devices/system/node").glob("node[0-9]*/meminfo"):
        lines = re.findall(r"^Node \d+ (\S+):\s+(\d+) kB$", table.read_text(encoding="ascii"), re.MULTILINE)
        sizes = {name: int(size) * 1024 for name, size in lines}
        total += sizes["MemTotal"]
        free += sizes["MemFree"] + sum(sizes.get(name, 0) for name in _GIVEN_BACK)
    if not total:
        raise ValueError("it names no memory")
    return total, max(0, free - KERNEL_KEEPS)


def _engine_memory(sys: Path) -> tuple[int | None, int]:
    """(the most the engine's service may have, what it has now). (None, 0) where it does not run or has no limit."""
    group = sys / "fs/cgroup/system.slice" / ENGINE_UNIT
    try:
        limit = (group / "memory.max").read_text(encoding="ascii").strip()
        held = re.search(r"^anon (\d+)$", (group / "memory.stat").read_text(encoding="ascii"), re.MULTILINE)
    except OSError:
        return None, 0
    return None if limit == "max" else int(limit), int(held[1]) if held else 0


def _processors(cpu: Path) -> int:
    """Counts a list like 0-3,6."""
    ranges = [part.split("-") for part in (cpu / "online").read_text(encoding="ascii").strip().split(",")]
    return sum(int(ends[-1]) - int(ends[0]) + 1 for ends in ranges)


def _generation(cpu: Path) -> int:
    features = (cpu / "modalias").read_text(encoding="ascii").partition("feature:")[2]
    abilities = {int(number, 16) for number in re.findall(r"[0-9A-F]+", features)}
    generation = 1
    for added in _ABILITIES:
        if not added <= abilities:
            break
        generation += 1
    return generation


def _graphics(sys: Path) -> tuple[str, ...]:
    found = []
    for device in sorted((sys / "bus/pci/devices").glob("*")):
        if (device / "class").read_text(encoding="ascii").startswith(_DISPLAY_CLASS):
            maker = (device / "vendor").read_text(encoding="ascii").strip()
            found.append(_MAKERS.get(maker, f"unknown ({maker})"))
    return tuple(found)


def read_machine(root: Path = Path("/")) -> Machine:
    """What this computer has right now. A model that is loaded counts as free: only one is loaded at a time."""
    sys, cpu = root / "sys", root / "sys/devices/system/cpu"
    try:
        memory, free = _memory(sys)
        limit, held = _engine_memory(sys)
        available = free + held
        return Machine(
            memory=memory,
            available=available if limit is None else min(available, limit),
            processors=_processors(cpu),
            generation=_generation(cpu),
            graphics=_graphics(sys),
        )
    except (OSError, ValueError, KeyError) as error:
        raise MachineError(f"This computer does not say what it has ({error}).") from error

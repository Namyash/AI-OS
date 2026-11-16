"""The disks a person may choose from, each one already judged by the engine's own safety rules.

Whole disks are read from ``/sys/block``. Each is passed to ``installer.target.resolve_target``, the function the engine
itself uses before it touches anything, so what the wizard offers and what the engine accepts cannot disagree: a disk
is ``eligible`` exactly when the engine would not refuse it, and when it would, ``reason`` is the engine's stable
identifier and ``detail`` its one-line explanation (for example that this is the medium the system booted from).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from installer.errors import SafetyError
from installer.host import Host
from installer.plan import TargetSpec
from installer.target import DEV, SECTOR_BYTES, SYS_BLOCK, resolve_target

# Kernel block devices that are not disks a person installs to: loop devices, RAM disks, compressed RAM, device-mapper
# and software-RAID volumes, optical and floppy drives, network block devices, the null test device.
NON_DISK_PREFIXES = ("loop", "ram", "zram", "dm-", "md", "sr", "fd", "nbd", "nullb")
# A kernel disk name as the engine's plan accepts it under /dev (sda, vdb, nvme0n1, mmcblk0, xvda).
DISK_NAME = re.compile(r"[A-Za-z0-9_-]{1,32}")
MAX_DISKS = 32
_PCI_ID = re.compile(r"0x[0-9a-fA-F]{1,8}")
_TEXT_LIMIT = 48


@dataclass(frozen=True)
class DiskInfo:
    name: str
    size_bytes: int
    model: str
    removable: bool
    eligible: bool
    reason: str | None = None
    detail: str | None = None

    def to_json(self) -> dict[str, object]:
        return asdict(self)


def clean_text(value: str, limit: int = _TEXT_LIMIT) -> str:
    """``value`` as one short printable-ASCII line. Hardware reports these strings: a USB stick can say anything."""
    printable = "".join(char if 0x20 <= ord(char) < 0x7F else " " for char in value)
    return " ".join(printable.split())[:limit]


def _read(host: Host, path: str) -> str | None:
    try:
        return host.read_text(path).strip()
    except OSError:
        return None


def _size_bytes(host: Host, name: str) -> int:
    sectors = _read(host, f"{SYS_BLOCK}/{name}/size")
    return int(sectors) * SECTOR_BYTES if sectors is not None and sectors.isdigit() else 0


def list_disks(host: Host) -> list[DiskInfo]:
    """Every whole disk the kernel knows, in name order, each with the engine's verdict. Empty drives are left out."""
    try:
        names = host.listdir(SYS_BLOCK)
    except OSError:
        return []
    disks: list[DiskInfo] = []
    for name in sorted(names):
        if name.startswith(NON_DISK_PREFIXES) or not DISK_NAME.fullmatch(name):
            continue
        size = _size_bytes(host, name)
        if size == 0:  # a card reader with no card, or a device that does not report a size
            continue
        disks.append(_describe(host, name, size))
        if len(disks) == MAX_DISKS:
            break
    return disks


def _vendor_name(text: str) -> str:
    """The vendor as a person reads it. Virtio and some controllers report only a PCI id (``0x1af4``): not a name."""
    return "" if _PCI_ID.fullmatch(text) else text


def _describe(host: Host, name: str, size: int) -> DiskInfo:
    vendor = _vendor_name(clean_text(_read(host, f"{SYS_BLOCK}/{name}/device/vendor") or ""))
    model = clean_text(_read(host, f"{SYS_BLOCK}/{name}/device/model") or "")
    removable = _read(host, f"{SYS_BLOCK}/{name}/removable") == "1"
    label = clean_text(f"{vendor} {model}")
    try:
        resolve_target(TargetSpec(path=f"{DEV}/{name}"), host)
    except SafetyError as refusal:
        return DiskInfo(name, size, label, removable, False, refusal.reason, clean_text(str(refusal), 200))
    return DiskInfo(name, size, label, removable, True)

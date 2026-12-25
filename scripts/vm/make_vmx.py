"""Writes a locked-down VMware Workstation/Player machine file (``.vmx``) for the Private AI OS ISO.

    python scripts/vm/make_vmx.py --iso PATH-TO.iso --name pai --output pai.vmx

The file describes the hardware (memory, processors, one SATA disk, the ISO as a CD, a NAT network card that the
guest's own firewall then blocks) and turns off every channel through which VMware lets the host reach into a guest:
clipboard, drag and drop, shared folders, disk shrink and wipe, tools auto-install, USB, sound, 3D acceleration, the
VNC server, and suspend and snapshots (a memory snapshot writes the guest's RAM, and with it the disk key, to the
host's disk).

Without ``--output`` the text goes to standard output. Do not redirect that into a file in Windows PowerShell: its ``>``
writes UTF-16, which is not what the file says it is and not what VMware reads.

The keys come from VMware's own security hardening guidance. VMware ignores a key it does not know, so a key that a
newer version renamed would be skipped without a message: the recorded run in ``docs/installation/HYPERVISORS.md`` is
what confirms the settings took (it checks them in the product's own settings window). Nothing here talks to VMware.
The disk file is not created by this script: ``vmware-vdiskmanager -c -s 40GB -a lsilogic -t 0 pai-disk.vmdk`` makes it.

Standard library only; ``render_vmx`` is pure and unit-tested (``tests/security/test_vm_kit.py``).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

# Every setting that turns a host-to-guest channel off, with what it closes. A test requires each in the output.
ISOLATION: tuple[tuple[str, str, str], ...] = (
    ("isolation.tools.copy.disable", "TRUE", "clipboard: copying from the guest to the host"),
    ("isolation.tools.paste.disable", "TRUE", "clipboard: pasting from the host into the guest"),
    ("isolation.tools.dnd.disable", "TRUE", "drag and drop"),
    ("isolation.tools.setGUIOptions.enable", "FALSE", "the guest changing the host window"),
    ("isolation.tools.hgfs.disable", "TRUE", "shared folders (HGFS)"),
    ("isolation.tools.autoInstall.disable", "TRUE", "VMware Tools installing themselves"),
    ("isolation.tools.diskShrink.disable", "TRUE", "disk shrink from the guest"),
    ("isolation.tools.diskWiper.disable", "TRUE", "disk wipe from the guest"),
    ("isolation.device.connectable.disable", "TRUE", "the guest connecting and disconnecting devices"),
    ("sharedFolder.maxNum", "0", "no shared folder can be added"),
    ("hgfs.mapRootShare", "FALSE", "no host root share"),
    ("hgfs.linkRootShare", "FALSE", "no host root share link"),
    ("usb.present", "FALSE", "USB"),
    ("ehci.present", "FALSE", "USB 2"),
    ("sound.present", "FALSE", "sound"),
    ("floppy0.present", "FALSE", "floppy"),
    ("mks.enable3d", "FALSE", "3D acceleration (a larger host attack surface)"),
    ("RemoteDisplay.vnc.enabled", "FALSE", "a VNC server on the host for this machine"),
    ("tools.syncTime", "FALSE", "time sync with the host"),
    ("suspend.disabled", "TRUE", "suspend (writes guest RAM, and the disk key, to the host's disk)"),
    ("snapshot.disabled", "TRUE", "snapshots (a memory snapshot does the same)"),
)

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}")
FIRMWARES = ("bios", "efi")
NETWORKS = ("nat", "none")


class VmxError(ValueError):
    """The request cannot be written as a machine file."""


@dataclass(frozen=True)
class VmxConfig:
    iso: str
    name: str = "pai"
    memory_mib: int = 8192
    cpus: int = 4
    firmware: str = "bios"
    network: str = "nat"
    disk_file: str = "pai-disk.vmdk"
    serial_file: str | None = None  # a file the guest's serial console is written to: how the boot self-check is read


def _quoted(value: str, what: str) -> str:
    """A value for a .vmx line. Quotes, line breaks and control characters would change the file's structure.

    ``|`` starts an escape in these files (``|22`` is a quote, ``|0A`` a line break), so a real one is written ``|7C``.
    """
    if not value or any(ord(char) < 0x20 or ord(char) == 0x7F or char == '"' for char in value):
        raise VmxError(f"{what} must be text without quotes, line breaks or control characters")
    return '"' + value.replace("|", "|7C") + '"'


def render_vmx(config: VmxConfig) -> str:
    if not _NAME.fullmatch(config.name):
        raise VmxError("name must be 1 to 64 letters, digits, spaces, '.', '_' or '-', starting with a letter or digit")
    if config.firmware not in FIRMWARES:
        raise VmxError(f"firmware must be one of {', '.join(FIRMWARES)}")
    if config.network not in NETWORKS:
        raise VmxError(f"network must be one of {', '.join(NETWORKS)}")
    if not 2048 <= config.memory_mib <= 1_048_576 or config.memory_mib % 4:
        raise VmxError("memory must be a multiple of 4 MiB, from 2048 to 1048576")
    if not 1 <= config.cpus <= 128:
        raise VmxError("cpus must be from 1 to 128")

    lines = [
        '.encoding = "UTF-8"',
        "# Private AI OS: a locked-down machine. See docs/installation/HYPERVISORS.md.",
        'config.version = "8"',
        'virtualHW.version = "19"',
        f"displayName = {_quoted(config.name, 'name')}",
        'guestOS = "debian12-64"',
        f'memsize = "{config.memory_mib}"',
        f'numvcpus = "{config.cpus}"',
        f'firmware = "{config.firmware}"',
        "",
        "# One SATA disk, and the ISO as a CD on the same controller",
        'sata0.present = "TRUE"',
        'sata0:0.present = "TRUE"',
        f"sata0:0.fileName = {_quoted(config.disk_file, 'disk_file')}",
        'sata0:1.present = "TRUE"',
        'sata0:1.deviceType = "cdrom-image"',
        f"sata0:1.fileName = {_quoted(config.iso, 'iso')}",
        'sata0:1.startConnected = "TRUE"',
        "",
    ]
    if config.network == "nat":
        lines += ['ethernet0.present = "TRUE"', 'ethernet0.connectionType = "nat"', 'ethernet0.virtualDev = "e1000e"']
    else:
        lines += ['ethernet0.present = "FALSE"']
    lines.append("")
    if config.serial_file is not None:
        lines += [
            "# The guest's serial console in a file; with `console=ttyS0 pai.selfcheck=1` on the ISO's kernel line,",
            "# the boot self-check is in it",
            'serial0.present = "TRUE"',
            'serial0.fileType = "file"',
            f"serial0.fileName = {_quoted(config.serial_file, 'serial_file')}",
            "",
        ]
    lines.append("# Every channel from the host into the guest, closed")
    for key, value, meaning in ISOLATION:  # a comment on its own line: a .vmx has no trailing comments
        lines += [f"# {meaning}", f'{key} = "{value}"']
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write a locked-down .vmx for the Private AI OS ISO.")
    parser.add_argument("--iso", required=True, help="path of the ISO as VMware will see it")
    parser.add_argument("--name", default="pai")
    parser.add_argument("--memory-mib", type=int, default=8192)
    parser.add_argument("--cpus", type=int, default=4)
    parser.add_argument("--firmware", choices=FIRMWARES, default="bios")
    parser.add_argument("--network", choices=NETWORKS, default="nat")
    parser.add_argument("--disk-file", default="pai-disk.vmdk")
    parser.add_argument("--serial-file", default=None, help="write the guest's serial console to this file")
    parser.add_argument("--output", type=Path, default=None, help="the .vmx to create (default: standard output)")
    args = parser.parse_args(argv)
    try:
        text = render_vmx(
            VmxConfig(
                iso=args.iso,
                name=args.name,
                memory_mib=args.memory_mib,
                cpus=args.cpus,
                firmware=args.firmware,
                network=args.network,
                disk_file=args.disk_file,
                serial_file=args.serial_file,
            )
        )
    except VmxError as error:
        print(f"make_vmx: {error}", file=sys.stderr)
        return 2
    data = text.encode("utf-8")  # what the file's first line says it is, whatever this system's own encoding
    if args.output is None:
        sys.stdout.buffer.write(data)
        return 0
    try:
        with args.output.open("xb") as handle:  # never over an existing file: VMware keeps the machine's identity in it
            handle.write(data)
    except FileExistsError:
        print(f"make_vmx: {args.output} already exists; delete it or choose another name", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"make_vmx: cannot write {args.output}: {error.strerror}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

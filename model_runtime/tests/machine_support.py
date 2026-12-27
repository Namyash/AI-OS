"""A computer made of files: what the kernel says about one in /sys."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

GIB = 1024**3
# The abilities of real processors, as /sys/devices/system/cpu/modalias numbers them (cut down to what is looked at).
FIRST_64_BIT = ("0000", "0019", "001A")
YEAR_2009 = (*FIRST_64_BIT, "0080", "0089", "0093", "0094", "0097")
YEAR_2013 = (*YEAR_2009, "008C", "009C", "009D", "0123", "0125", "0128")
YEAR_2017 = (*YEAR_2013, "0130", "0131", "013C", "013E", "013F")


def write(root: Path, name: str, text: str) -> None:
    path = root / "sys" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="ascii")


def memory_table(node: int, total: int, free: int, files: int = 0, notes: int = 0) -> str:
    sizes = {"MemTotal": total, "MemFree": free, "MemUsed": total - free}
    programs = GIB // 8  # is in use as well, but nobody gives it back
    sizes |= {"Active": files + programs, "Inactive": programs, "Active(anon)": programs, "Inactive(anon)": programs}
    sizes |= {"Active(file)": files, "Inactive(file)": 0, "KReclaimable": notes, "Slab": 2 * notes}
    lines = [f"Node {node} {name}: {size // 1024:>15} kB" for name, size in sizes.items()]
    return "\n".join([*lines, f"Node {node} HugePages_Total:     0", ""])


def make_machine(
    root: Path,
    *,
    memory: int = 8 * GIB,
    free: int = 5 * GIB,
    online: str = "0-3",
    abilities: Sequence[str] = YEAR_2013,
    cards: Sequence[tuple[str, str]] = (("0x030000", "0x15ad"),),
) -> Path:
    write(root, "devices/system/node/node0/meminfo", memory_table(0, memory, free))
    write(root, "devices/system/cpu/online", f"{online}\n")
    numbers = ",".join(abilities)
    write(root, "devices/system/cpu/modalias", f"cpu:type:x86,ven0000fam0006mod009E:feature:,{numbers},\n")
    for number, (kind, maker) in enumerate((("0x020000", "0x8086"), *cards)):  # the first one is a network card
        device = f"bus/pci/devices/0000-00-{number:02x}.0"  # with colons on a real one, which Windows does not allow
        write(root, f"{device}/class", f"{kind}\n")
        write(root, f"{device}/vendor", f"{maker}\n")
    return root


def make_engine_service(root: Path, limit: str, held: int) -> None:
    group = "fs/cgroup/system.slice/pai-llm.service"
    write(root, f"{group}/memory.max", f"{limit}\n")
    write(root, f"{group}/memory.stat", f"anon {held}\nfile 123\nanon_thp 0\n")

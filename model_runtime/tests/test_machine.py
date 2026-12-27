"""Reading what the computer has. The files are made here; on Linux the real ones are read as well."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from model_runtime.manager.machine import ENGINE_UNIT, KERNEL_KEEPS, MachineError, read_machine
from model_runtime.tests import machine_support
from model_runtime.tests.machine_support import GIB, make_engine_service, make_machine, memory_table, write

REPO = Path(__file__).resolve().parents[2]


def test_an_ordinary_virtual_machine(tmp_path: Path) -> None:
    found = read_machine(make_machine(tmp_path))
    assert (found.memory, found.available) == (8 * GIB, 5 * GIB - KERNEL_KEEPS)
    assert (found.processors, found.generation, found.graphics) == (4, 3, ("VMware",))


def test_what_the_kernel_gives_back_when_needed_counts_as_free(tmp_path: Path) -> None:
    make_machine(tmp_path)
    write(tmp_path, "devices/system/node/node0/meminfo", memory_table(0, 8 * GIB, GIB, files=2 * GIB, notes=GIB))
    assert read_machine(tmp_path).available == 4 * GIB - KERNEL_KEEPS


def test_the_memory_of_a_large_computer_lies_in_several_places(tmp_path: Path) -> None:
    make_machine(tmp_path)
    write(tmp_path, "devices/system/node/node1/meminfo", memory_table(1, 16 * GIB, 10 * GIB))
    found = read_machine(tmp_path)
    assert (found.memory, found.available) == (24 * GIB, 15 * GIB - KERNEL_KEEPS)


def test_less_than_what_the_kernel_keeps_is_nothing(tmp_path: Path) -> None:
    assert read_machine(make_machine(tmp_path, free=1000 * 1024)).available == 0


def test_the_engine_gets_no_more_than_its_service_may_have(tmp_path: Path) -> None:
    make_engine_service(make_machine(tmp_path), limit=str(3 * GIB), held=0)
    assert read_machine(tmp_path).available == 3 * GIB


@pytest.mark.parametrize("limit", ["max", str(6 * GIB)])
def test_the_memory_of_the_loaded_model_counts_as_free_because_only_one_is_loaded(tmp_path: Path, limit: str) -> None:
    make_engine_service(make_machine(tmp_path, free=2 * GIB), limit=limit, held=3 * GIB)
    assert read_machine(tmp_path).available == 5 * GIB - KERNEL_KEEPS


@pytest.mark.parametrize(("online", "number"), [("0", 1), ("0-11", 12), ("0-3,6,8-9", 7)])
def test_processors_are_counted(tmp_path: Path, online: str, number: int) -> None:
    assert read_machine(make_machine(tmp_path, online=online)).processors == number


@pytest.mark.parametrize(
    ("abilities", "generation"),
    [
        (machine_support.FIRST_64_BIT, 1),
        (machine_support.YEAR_2009, 2),
        (machine_support.YEAR_2013, 3),
        (machine_support.YEAR_2017, 4),
        ((*machine_support.YEAR_2009, "0125"), 2),  # one ability of the next generation does not make one
        ((*machine_support.FIRST_64_BIT, *machine_support.YEAR_2013[-6:]), 1),  # nor does a gap below it
    ],
)
def test_the_generation_of_the_processor_follows_from_its_abilities(
    tmp_path: Path, abilities: tuple[str, ...], generation: int
) -> None:
    assert read_machine(make_machine(tmp_path, abilities=abilities)).generation == generation


def test_every_graphics_card_is_named_and_nothing_else(tmp_path: Path) -> None:
    cards = (("0x030000", "0x80ee"), ("0x030200", "0x10de"), ("0x038000", "0xabcd"), ("0x040300", "0x10de"))
    assert read_machine(make_machine(tmp_path, cards=cards)).graphics == ("VirtualBox", "NVIDIA", "unknown (0xabcd)")


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("devices/system/node/node0/meminfo", None),
        ("devices/system/node/node0/meminfo", "Node 0 MemTotal: 8388608 kB\n"),
        ("devices/system/cpu/online", ""),
        ("devices/system/cpu/modalias", None),
        ("fs/cgroup/system.slice/pai-llm.service/memory.max", "a lot\n"),
        ("bus/pci/devices/0000-00-01.0/vendor", None),
    ],
    ids=["no memory", "nothing about free memory", "no processor", "no abilities", "no limit one can read", "no maker"],
)
def test_a_computer_that_says_something_else_than_linux_does_is_an_error_of_its_own(
    tmp_path: Path, name: str, content: str | None
) -> None:
    make_engine_service(make_machine(tmp_path), limit="max", held=0)
    read_machine(tmp_path)
    if content is None:
        (tmp_path / "sys" / name).unlink()
    else:
        write(tmp_path, name, content)
    with pytest.raises(MachineError) as caught:
        read_machine(tmp_path)
    assert str(caught.value).startswith("This computer does not say what it has (")


def test_the_service_that_is_looked_at_is_the_one_on_the_image() -> None:
    assert (REPO / "os/llm/rootfs/etc/systemd/system" / ENGINE_UNIT).is_file()


@pytest.mark.skipif(sys.platform != "linux", reason="reads the real /sys and /proc")
def test_on_this_computer_it_says_the_same_as_proc() -> None:
    """The backend cannot see /proc/meminfo and /proc/cpuinfo, but here they can be asked who is right."""
    memory = dict(re.findall(r"^(\w+):\s+(\d+) kB", Path("/proc/meminfo").read_text(encoding="ascii"), re.MULTILINE))
    found = read_machine()
    assert found.memory == int(memory["MemTotal"]) * 1024
    kernel_says = int(memory["MemAvailable"]) * 1024
    assert 0.8 * kernel_says - GIB / 4 < found.available < 1.05 * kernel_says, "never far more than there is"
    flags = re.search(r"^flags\s*:(.*)$", Path("/proc/cpuinfo").read_text(encoding="utf-8"), re.MULTILINE)
    assert flags is not None
    abilities = set(flags[1].split())
    assert (found.generation >= 3) == ({"avx2", "fma", "bmi2"} <= abilities)
    assert (found.generation >= 4) == ({"avx512f", "avx512bw", "avx512vl"} <= abilities)

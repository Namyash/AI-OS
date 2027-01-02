"""The time limits: they end a command that hangs, and never one that is only slow.

A limit that is too short fails an installation in which nothing is wrong, after most of an hour of work. That happened:
releasing the finished drive took 102 seconds on a busy computer, and 60 were allowed.
"""

from __future__ import annotations

import pytest

from installer.tests.fakes import FakeSystem
from installer.tests.support import scenario

RESERVE = 5
IN_THE_NEW_SYSTEM = ("chroot", "*")
# The longest time seen for each kind of command, in seconds: in test installations under software emulation, two at
# once on a computer that was short of memory. A longer time that is seen some day belongs in here.
LONGEST_SEEN: dict[tuple[str, ...], float] = {
    ("rsync",): 1_282,
    (*IN_THE_NEW_SYSTEM, "update-initramfs"): 695,
    (*IN_THE_NEW_SYSTEM, "apt-get"): 562,
    ("cryptsetup", "luksAddKey"): 167,
    ("umount",): 102,
    (*IN_THE_NEW_SYSTEM, "update-grub"): 100,
    (*IN_THE_NEW_SYSTEM, "grub-install"): 47,
    ("cryptsetup", "luksFormat"): 30,
    ("cryptsetup", "close"): 28,
    ("cryptsetup", "open"): 28,
    ("mkfs.ext4",): 7,
    ("sync",): 5,
    ("mount",): 5,
    (*IN_THE_NEW_SYSTEM, "useradd"): 4,
}


@pytest.mark.parametrize("command", LONGEST_SEEN, ids=" ".join)
def test_a_command_that_is_only_slow_does_not_fail_the_installation(command: tuple[str, ...]) -> None:
    system = FakeSystem.live_machine()
    system.takes(*command, seconds=RESERVE * LONGEST_SEEN[command])
    run = scenario(system)
    assert run.run() is True, run.result["error"]


def test_a_command_that_hangs_is_ended_and_everything_is_released() -> None:
    system = FakeSystem.live_machine()
    system.takes("rsync", seconds=10**9)
    run = scenario(system)
    assert run.run() is False
    assert "rsync timed out after" in run.result["error"]
    assert system.mounted_paths() == [] and system.mappings == {}

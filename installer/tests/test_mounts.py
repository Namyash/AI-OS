"""The kernel's mount and swap tables, as text."""

from __future__ import annotations

import pytest

from installer.errors import SafetyError
from installer.mounts import Mount, mounts_at_or_below, parse_mountinfo, parse_swaps, unescape

ROOT = "22 1 0:21 / / rw,relatime shared:1 - overlay overlay rw"
STICK = "36 22 8:17 / /mnt/My\\040Stick rw master:1 shared:7 - vfat /dev/sdb1 rw"


def test_each_line_becomes_a_mount_whatever_optional_fields_it_has() -> None:
    assert parse_mountinfo(f"{ROOT}\n\n{STICK}\n") == [
        Mount("0:21", "/", "overlay", "overlay"),
        Mount("8:17", "/mnt/My Stick", "vfat", "/dev/sdb1"),
    ]


@pytest.mark.parametrize("line", ["garbage", "22 1 0:21 / / rw", "22 1 0:21 / / rw - overlay"])
def test_a_line_that_cannot_be_read_is_an_error_because_it_could_be_the_target(line: str) -> None:
    with pytest.raises(SafetyError):
        parse_mountinfo(f"{ROOT}\n{line}\n")


def test_swap_areas_are_the_first_column_without_the_header() -> None:
    table = "Filename\tType\tSize\n/dev/sda5  partition 1024\n\n/swap\\040file file 10\n"
    assert parse_swaps(table) == ["/dev/sda5", "/swap file"]
    assert parse_swaps("") == []


def test_octal_escapes_are_undone() -> None:
    assert unescape("a\\040b\\011c\\134d") == "a b\tc\\d"


def test_a_path_that_only_starts_alike_is_not_below() -> None:
    mounts = [Mount("0:1", path, "ext4", "x") for path in ("/run/a", "/run/a/b", "/run/ab", "/run")]
    assert [m.mountpoint for m in mounts_at_or_below(mounts, "/run/a")] == ["/run/a", "/run/a/b"]
    assert len(mounts_at_or_below(mounts, "/")) == 4

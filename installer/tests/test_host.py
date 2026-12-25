"""``LinuxHost``: the installer's real eyes. Every method is run against real files, and against a described device.

A block device cannot be made without root, so the two methods that ask about one get a described ``stat`` result; the
test at the end asks the kernel about its own device nodes where there are any.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from installer import host as host_module
from installer.host import LinuxHost

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX file modes and symbolic links")


def test_paths_are_resolved_and_looked_up(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x", encoding="utf-8")
    host = LinuxHost()
    assert host.exists(str(tmp_path / "file")) and not host.exists(str(tmp_path / "absent"))
    assert host.realpath(str(tmp_path / "." / "file")) == os.path.realpath(tmp_path / "file")


@posix_only
def test_a_link_is_followed_to_the_device_it_names(tmp_path: Path) -> None:
    (tmp_path / "sda").write_text("", encoding="utf-8")
    (tmp_path / "by-id").symlink_to(tmp_path / "sda")
    assert LinuxHost().realpath(str(tmp_path / "by-id")) == os.path.realpath(tmp_path / "sda")


def test_text_is_read_even_when_it_is_not_utf8_and_a_missing_file_raises(tmp_path: Path) -> None:
    (tmp_path / "model").write_bytes(b"Disk \xff 1\n")
    assert LinuxHost().read_text(str(tmp_path / "model")) == "Disk \ufffd 1\n"
    with pytest.raises(OSError):
        LinuxHost().read_text(str(tmp_path / "absent"))


def test_a_directory_is_listed_in_name_order_and_a_missing_one_raises(tmp_path: Path) -> None:
    for name in ("sdb", "loop0", "sda"):
        (tmp_path / name).mkdir()
    assert LinuxHost().listdir(str(tmp_path)) == ["loop0", "sda", "sdb"]
    with pytest.raises(OSError):
        LinuxHost().listdir(str(tmp_path / "absent"))


def described(monkeypatch: pytest.MonkeyPatch, mode: int) -> None:
    monkeypatch.setattr(host_module.os, "stat", lambda _path: SimpleNamespace(st_mode=mode, st_rdev=0x801))
    monkeypatch.setattr(host_module.os, "major", lambda device: device >> 8, raising=False)
    monkeypatch.setattr(host_module.os, "minor", lambda device: device & 0xFF, raising=False)


def test_a_block_device_is_recognised_with_its_number(monkeypatch: pytest.MonkeyPatch) -> None:
    described(monkeypatch, stat.S_IFBLK | 0o660)
    assert LinuxHost().is_block_device("/dev/sda1") is True
    assert LinuxHost().devt("/dev/sda1") == "8:1"


@pytest.mark.parametrize("kind", [stat.S_IFCHR, stat.S_IFREG, stat.S_IFDIR], ids=["character", "file", "directory"])
def test_nothing_else_is_a_block_device(monkeypatch: pytest.MonkeyPatch, kind: int) -> None:
    described(monkeypatch, kind)
    assert LinuxHost().is_block_device("/dev/thing") is False
    assert LinuxHost().devt("/dev/thing") is None


def test_a_node_that_is_not_there_is_not_a_block_device(tmp_path: Path) -> None:
    assert LinuxHost().is_block_device(str(tmp_path / "absent")) is False
    assert LinuxHost().devt(str(tmp_path / "absent")) is None


def test_a_secret_file_is_created_with_its_parents_and_never_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "work" / "helper" / "recovery-key"
    LinuxHost().write_secret_file(str(path), "AAAA-BBBB")
    assert path.read_text(encoding="ascii") == "AAAA-BBBB"
    with pytest.raises(FileExistsError):
        LinuxHost().write_secret_file(str(path), "CCCC-DDDD")
    assert path.read_text(encoding="ascii") == "AAAA-BBBB"


def test_a_secret_file_that_cannot_be_written_whole_is_not_left_behind(tmp_path: Path) -> None:
    path = tmp_path / "recovery-key"
    with pytest.raises(UnicodeEncodeError):
        LinuxHost().write_secret_file(str(path), "not ascii: \u00e9")
    assert not path.exists()


def test_removing_a_file_twice_is_harmless(tmp_path: Path) -> None:
    (tmp_path / "key").write_text("x", encoding="utf-8")
    for _ in range(2):
        LinuxHost().remove_file(str(tmp_path / "key"))
    assert not (tmp_path / "key").exists()


def test_the_clock_moves_forward_while_it_sleeps() -> None:
    host = LinuxHost()
    before = host.monotonic()
    host.sleep(0.02)
    assert host.monotonic() > before


@pytest.mark.skipif(sys.platform != "linux", reason="asks the running Linux kernel")
def test_the_running_kernels_own_tables_can_be_read() -> None:
    from installer.mounts import parse_mountinfo, parse_swaps
    from installer.target import MOUNTINFO, SWAPS

    host = LinuxHost()
    assert any(mount.mountpoint == "/" for mount in parse_mountinfo(host.read_text(MOUNTINFO)))
    parse_swaps(host.read_text(SWAPS))
    assert host.is_block_device("/dev/null") is False

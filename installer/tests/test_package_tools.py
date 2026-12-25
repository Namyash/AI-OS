"""The live-package purge with the real apt-get and dpkg: whatever happens to it, dpkg must not go on by itself.

Everything apt and dpkg read and write is below a temporary directory, so this needs no privileges and changes nothing
on the machine it runs on.
"""

from __future__ import annotations

import os
import shutil
import signal
import threading
import time
from pathlib import Path

import pytest

from installer import runner as runner_module
from installer.errors import CommandTimeout
from installer.runner import SubprocessRunner
from installer.steps.configure import PURGE_PACKAGES

pytestmark = pytest.mark.skipif(
    shutil.which("apt-get") is None or shutil.which("dpkg") is None, reason="needs Debian's apt-get and dpkg"
)

PACKAGE = "pai-test-package"


class SmallSystem:
    """A dpkg database with one installed package, whose removal script does what the test says."""

    def __init__(self, root: Path, removal_script: str) -> None:
        self.root, self.started, self.finished = root, root / "started", root / "finished"
        info = root / "var/lib/dpkg/info"
        for directory in ("updates", "triggers", "info"):
            (info.parent / directory).mkdir(parents=True)
        for directory in ("etc/apt", "var/lib/apt/lists/partial", "var/cache/apt/archives/partial", "var/log/apt"):
            (root / directory).mkdir(parents=True)
        (info.parent / "available").touch()
        (info.parent / "status").write_text(
            f"Package: {PACKAGE}\nStatus: install ok installed\nMaintainer: nobody <nobody@example.org>\n"
            "Architecture: all\nVersion: 1\nDescription: a package for a test\n\n",
            encoding="utf-8",
        )
        (info / f"{PACKAGE}.list").write_text("/.\n", encoding="utf-8")
        script = info / f"{PACKAGE}.prerm"
        script.write_text(
            f"#!/bin/sh\necho $PPID $$ > '{self.started}.part'; mv '{self.started}.part' '{self.started}'\n"
            f"{removal_script}\ntouch '{self.finished}'\n",
            encoding="utf-8",
        )
        script.chmod(0o755)

    def purge(self) -> list[str]:
        """The installer's own command, with options that lead apt and dpkg to this system instead of the real one."""
        dpkg = (f"--root={self.root}", "--force-not-root", "--force-script-chrootless", "--force-bad-path")
        settings = (
            f"Dir={self.root}",
            f"Dir::State::status={self.root}/var/lib/dpkg/status",
            f"Dir::Bin::dpkg={shutil.which('dpkg')}",
            *(f"Dpkg::Options::={option}" for option in dpkg),
        )
        return [*PURGE_PACKAGES, PACKAGE, *(word for setting in settings for word in ("--option", setting))]

    def pids(self) -> tuple[int, int]:
        """dpkg and the package's script, once they are at work."""
        deadline = time.monotonic() + 30
        while not self.started.exists():
            assert time.monotonic() < deadline, "the removal never started"
            time.sleep(0.02)
        dpkg, script = self.started.read_text(encoding="utf-8").split()
        return int(dpkg), int(script)

    def installed(self) -> bool:
        return "Status: install ok installed" in (self.root / "var/lib/dpkg/status").read_text(encoding="utf-8")


def running() -> dict[int, runner_module._Process]:
    return {process.pid: process for process in runner_module._running_processes()}


def test_the_purge_removes_the_package(tmp_path: Path) -> None:
    system = SmallSystem(tmp_path, "true")
    result = SubprocessRunner().run(system.purge(), timeout=60)
    assert result.returncode == 0, result.stderr
    assert system.finished.exists() and not system.installed()


def test_a_removal_that_hangs_is_ended_with_everything_that_belongs_to_it(tmp_path: Path) -> None:
    system = SmallSystem(tmp_path, "sleep 4321")
    with pytest.raises(CommandTimeout):
        SubprocessRunner().run(system.purge(), timeout=5)
    assert [pid for pid in system.pids() if pid in running()] == [], "still at work on the disk being released"
    assert not system.finished.exists()


def test_when_apt_get_itself_dies_the_step_is_not_over_before_dpkg_is(tmp_path: Path) -> None:
    """The kernel may end apt-get when memory runs out. The roll-back must not start while dpkg is still writing."""
    system = SmallSystem(tmp_path, "sleep 1")

    def end_apt_get() -> None:
        dpkg, _script = system.pids()
        os.kill(running()[dpkg].parent, signal.SIGKILL)

    threading.Thread(target=end_apt_get, daemon=True).start()
    result = SubprocessRunner().run(system.purge(), timeout=60)
    assert result.returncode == -signal.SIGKILL
    assert system.finished.exists(), "the package's script was still running"
    assert [pid for pid in system.pids() if pid in running()] == []

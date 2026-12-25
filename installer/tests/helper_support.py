"""Building blocks for the install helper's tests: a launcher that plays an engine's output, and a ready job."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

from installer.helper.job import InstallJob
from installer.tests.fakes import GIB, FakeSystem
from installer.tests.support import PASSPHRASE, RECOVERY_TEXT

HANG_TIMEOUT = 30.0  # seconds to wait for what must come: only a test that hangs takes this long
WORK_DIR = "/run/pai-install"
RECOVERY_KEY_PATH = f"{WORK_DIR}/helper/recovery-key"
PLAN_PATH = f"{WORK_DIR}/helper/plan.json"

START_ARGUMENTS: dict[str, Any] = {
    "disk": "sda",
    "size_bytes": 64 * GIB,
    "confirm_name": "sda",
    "username": "owner",
    "hostname": "pai",
    "passphrase": PASSPHRASE,
}


def plan_event(*steps: str) -> dict[str, Any]:
    return {"event": "plan", "steps": list(steps)}


def step_event(name: str, state: str, detail: str = "") -> dict[str, Any]:
    return {"event": "step", "name": name, "state": state, "detail": detail}


def result_event(ok: bool, error: str = "") -> dict[str, Any]:
    return {"event": "result", "ok": ok, "error": error}


def successful_run(*steps: str) -> list[dict[str, Any]]:
    names = steps or ("resolve-target", "wipe", "close")
    events = [plan_event(*names)]
    for name in names:
        events += [step_event(name, "start"), step_event(name, "done", f"{name} ok")]
    return [*events, result_event(True)]


class FakeChild:
    """What a spawned engine looks like to the helper: lines, then an exit status. ``gate`` holds back the lines
    after ``hold_after`` events until a test sets it, so a test can look at the helper while the "engine" runs."""

    def __init__(
        self, events: Sequence[dict[str, Any] | str], exit_status: int, gate: threading.Event | None, hold_after: int
    ):
        self._events, self._exit_status, self._gate, self._hold_after = list(events), exit_status, gate, hold_after
        self.terminated = False

    def lines(self) -> Iterator[str]:
        for index, event in enumerate(self._events):
            if self._gate is not None and index == self._hold_after:
                assert self._gate.wait(HANG_TIMEOUT), "the test never released the fake engine"
            yield event if isinstance(event, str) else json.dumps(event)

    def wait(self) -> int:
        return self._exit_status

    def terminate(self) -> None:
        self.terminated = True


@dataclass
class FakeLauncher:
    system: FakeSystem
    events: list[dict[str, Any] | str] = field(default_factory=successful_run)
    exit_status: int = 0
    write_recovery_key: bool = True
    refuse_to_start: bool = False
    gate: threading.Event | None = None
    hold_after: int = 0
    spawned: list[tuple[list[str], bytes, str]] = field(default_factory=list)
    children: list[FakeChild] = field(default_factory=list)
    plan_text_at_spawn: str = ""

    def spawn(self, argv: Sequence[str], *, stdin: bytes, cwd: str) -> FakeChild:
        if self.refuse_to_start:
            raise OSError("no such program")
        self.spawned.append((list(argv), stdin, cwd))
        self.plan_text_at_spawn = self.system.secret_files.get(PLAN_PATH, ("", 0))[0]
        if self.write_recovery_key:
            self.system.write_secret_file(RECOVERY_KEY_PATH, RECOVERY_TEXT)  # the engine writes it before it destroys
        child = FakeChild(self.events, self.exit_status, self.gate, self.hold_after)
        self.children.append(child)
        return child


def make_job(
    system: FakeSystem | None = None, launcher: FakeLauncher | None = None
) -> tuple[InstallJob, FakeSystem, FakeLauncher]:
    system = system or FakeSystem.live_machine()
    launcher = launcher or FakeLauncher(system)
    return InstallJob(system, launcher, system, work_dir=WORK_DIR, code_dir="/opt/pai"), system, launcher


def wait_for(condition: Callable[[], bool], what: str, timeout: float = HANG_TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.005)


def wait_for_phase(job: InstallJob, phase: str) -> None:
    wait_for(lambda: job.state()["phase"] == phase, f"phase {phase}")

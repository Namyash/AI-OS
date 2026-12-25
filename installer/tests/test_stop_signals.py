"""The engine as a real process that is told to stop, the way a service manager does it: more than one signal."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from installer.errors import EXIT_FAILURE
from installer.tests.support import RECOVERY_FILE, plan_document

REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX signals")

# The real command line and the real signal handlers around the fake machine. The copy "runs" until it is interrupted;
# every unmount takes a moment, so the second signal is certain to arrive while the roll-back is under way.
DRIVER = """
import json, sys, time
from installer.cli import main
from installer.tests.fakes import FakeSystem

system = FakeSystem.live_machine()
plain = system.run

def run(argv, **options):
    if argv[0] == "rsync":
        print("copying", file=sys.stderr, flush=True)
        time.sleep(60)
    if argv[0] == "umount":
        print("unmounting", file=sys.stderr, flush=True)
        time.sleep(0.2)
    return plain(argv, **options)

system.run = run
code = main(["--plan", sys.argv[1]], runner=system, host=system, geteuid=lambda: 0, stderr=open("/dev/null", "w"))
print(json.dumps({"mappings": system.mappings, "mounts": system.mounted_paths(), "keys": list(system.secret_files)}))
sys.exit(code)
"""


def start(tmp_path: Path) -> subprocess.Popen[str]:
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(plan_document()), encoding="utf-8")
    return subprocess.Popen(  # noqa: S603 - fixed arguments
        [sys.executable, "-c", DRIVER, str(plan)],
        cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env={"PYTHONPATH": str(REPO), "PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
    )  # fmt: skip


def until(process: subprocess.Popen[str], line: str) -> None:
    assert process.stderr is not None
    for text in process.stderr:
        if text.strip() == line:
            return
    raise AssertionError(f"the engine ended before it said {line!r}")


@pytest.mark.parametrize("second", [signal.SIGTERM, signal.SIGINT])
def test_a_stop_and_another_one_during_the_roll_back_still_leave_nothing_behind(
    tmp_path: Path, second: signal.Signals
) -> None:
    process = start(tmp_path)
    until(process, "copying")
    process.send_signal(signal.SIGTERM)
    until(process, "unmounting")
    process.send_signal(second)
    out, err = process.communicate(timeout=30)

    *events, left = [json.loads(text) for text in out.splitlines()]
    assert left == {"mappings": {}, "mounts": [], "keys": []}, f"left behind after a stop: {left}"
    assert RECOVERY_FILE not in left["keys"]
    assert events[-1] == {"event": "result", "ok": False, "error": "step copy-system failed: stopped by signal 15"}
    assert {"event": "step", "name": "rollback", "state": "done", "detail": "everything released"} in events
    assert process.returncode == EXIT_FAILURE and "Traceback" not in err


def test_programs_started_during_the_roll_back_do_not_die_from_the_same_signals() -> None:
    """systemd signals every process of the service: ``cryptsetup close`` must survive it, or the volume stays open."""
    code = (
        "from installer.cli import _hold_interrupts; from installer.runner import SubprocessRunner; _hold_interrupts();"
        "r = SubprocessRunner().run(['sh', '-c', 'kill -TERM $$; kill -INT $$; echo survived'], timeout=20);"
        "print(r.returncode, r.stdout.strip())"
    )
    done = subprocess.run(  # noqa: S603 - fixed arguments
        [sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=30, check=False,
    )  # fmt: skip
    assert done.stdout.strip() == "0 survived", done.stderr

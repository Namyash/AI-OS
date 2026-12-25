"""The command runner: list argv only, explicit environment, secrets on stdin only, redacted errors, timeouts."""

from __future__ import annotations

import io
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from installer import runner as runner_module
from installer.errors import CommandError, CommandTimeout
from installer.log import REDACTED, register_secret
from installer.runner import (
    BASE_ENVIRONMENT,
    Commander,
    CommandResult,
    SubprocessLauncher,
    SubprocessRunner,
    build_environment,
)
from installer.secret import Secret
from installer.tests.fakes import FakeSystem
from installer.tests.helper_support import HANG_TIMEOUT

posix_only = pytest.mark.skipif(
    os.name != "posix", reason="process groups and the environment of a bare process: POSIX only"
)
SECRET = "hunter2-hunter2-hunter2"  # noqa: S105 - a test value


class Recording:
    def __init__(self, result: CommandResult) -> None:
        self.result = result
        self.seen: list[tuple[list[str], float, bytes | None, dict[str, str] | None]] = []

    def run(self, argv, *, timeout, stdin=None, extra_env=None):
        self.seen.append((list(argv), timeout, stdin, extra_env))
        return self.result


@pytest.mark.parametrize("argv", ["ls -l", "", [], ["ls", 5], ["ls", "a\0b"], None])
def test_only_a_list_of_strings_is_a_command(argv: object) -> None:
    runner = Recording(CommandResult(0))
    with pytest.raises(TypeError):
        Commander(runner).run(argv, timeout=1)  # type: ignore[arg-type]
    assert runner.seen == []


def test_a_shell_metacharacter_in_an_argument_is_just_data() -> None:
    runner = Recording(CommandResult(0))
    Commander(runner).run(["echo", "a; rm -rf /", "$(id)"], timeout=1)
    assert runner.seen[0][0] == ["echo", "a; rm -rf /", "$(id)"]


def test_a_secret_stdin_is_passed_as_exact_bytes_and_never_logged(log_buffer: io.StringIO) -> None:
    register_secret(SECRET)
    runner = Recording(CommandResult(0))
    Commander(runner).run(["cryptsetup", "open"], timeout=5, stdin=Secret(SECRET))
    assert runner.seen[0][2] == SECRET.encode()
    assert SECRET not in log_buffer.getvalue()
    assert f"stdin: {len(SECRET)} bytes" in log_buffer.getvalue()


def test_a_failure_raises_with_redacted_output_and_the_argv() -> None:
    register_secret(SECRET)
    runner = Recording(CommandResult(2, "", f"bad key {SECRET}\n"))
    with pytest.raises(CommandError) as caught:
        Commander(runner).run(["cryptsetup", "open"], timeout=5)
    assert "exit 2" in str(caught.value) and SECRET not in str(caught.value) and REDACTED in str(caught.value)
    assert caught.value.argv == ("cryptsetup", "open") and caught.value.returncode == 2


def test_check_false_returns_the_raw_result() -> None:
    result = Commander(Recording(CommandResult(3, "out", "err"))).run(["x"], timeout=1, check=False)
    assert (result.returncode, result.stdout, result.stderr) == (3, "out", "err")


def test_only_whitelisted_environment_variables_can_be_added() -> None:
    assert build_environment({"DEBIAN_FRONTEND": "noninteractive"}) == {
        **BASE_ENVIRONMENT,
        "DEBIAN_FRONTEND": "noninteractive",
    }
    for name in ("PASSPHRASE", "LUKS_KEY", "PATH_EXTRA", "HOME"):
        with pytest.raises(ValueError, match="not allowed"):
            build_environment({name: "x"})
    with pytest.raises(ValueError):
        Commander(Recording(CommandResult(0))).run(["x"], timeout=1, extra_env={"SECRET": SECRET})


def test_the_fake_system_is_a_valid_runner() -> None:
    system = FakeSystem()
    with pytest.raises(AssertionError, match="does not know"):
        Commander(system).run(["no-such-tool"], timeout=1)


@posix_only
def test_the_real_runner_gives_the_child_only_the_built_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAI_SECRET_FOR_TEST", SECRET)
    result = SubprocessRunner().run(["env"], timeout=10)
    lines = dict(line.split("=", 1) for line in result.stdout.splitlines())
    assert SECRET not in result.stdout
    assert set(lines) <= set(BASE_ENVIRONMENT) | {"PWD", "SHLVL", "_", "OLDPWD"}
    assert lines["PATH"] == BASE_ENVIRONMENT["PATH"]


def test_the_real_runner_feeds_stdin_exactly_and_captures_output() -> None:
    code = "import sys; data = sys.stdin.buffer.read(); sys.stdout.write(str(len(data))); sys.stderr.write('e')"
    result = SubprocessRunner().run([sys.executable, "-c", code], timeout=30, stdin=b"abc\ndef")
    assert (result.returncode, result.stdout, result.stderr) == (0, "7", "e")


def test_without_stdin_the_child_gets_end_of_file_not_the_terminal() -> None:
    code = "import sys; sys.stdout.write(repr(sys.stdin.read()))"
    assert SubprocessRunner().run([sys.executable, "-c", code], timeout=30).stdout == "''"


def test_a_missing_program_is_reported_as_exit_127() -> None:
    result = SubprocessRunner().run(["definitely-not-installed-tool-xyz"], timeout=5)
    assert result.returncode == 127 and "not found" in result.stderr


def test_a_command_that_exceeds_its_timeout_is_killed() -> None:
    with pytest.raises(CommandTimeout, match="timed out"):
        SubprocessRunner().run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.5)


linux_only = pytest.mark.skipif(sys.platform != "linux", reason="looks at processes in /proc")


def is_running(pid: int) -> bool:
    """A process that has ended but was not collected yet (a zombie) does nothing any more: it does not count."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):
        return False
    return stat.rpartition(")")[2].split()[0] not in "ZX"


def pids_written_to(path: Path) -> list[int]:
    deadline = time.monotonic() + HANG_TIMEOUT
    while time.monotonic() < deadline:
        if path.exists() and path.read_text(encoding="utf-8").endswith("\n"):
            return [int(word) for word in path.read_text(encoding="utf-8").split()]
        time.sleep(0.02)
    raise AssertionError("the program never started")


# A shell that starts a second program and waits for it, as update-initramfs does. The second one may be given a session
# of its own, as apt-get gives dpkg, and may do the same with a third.
CHILDREN = {
    "in-its-own-group": "sleep 4321 &",
    "in-a-session-of-its-own": "setsid sleep 4321 &",
    "in-a-session-begun-by-a-child": """setsid sh -c 'setsid sleep 4321 & echo $! > "$0.third"; wait' "$1" &""",
}
WRITE_THE_NUMBERS = """
while [ -n "$2" ] && [ ! -s "$1.third" ]; do sleep 0.01; done
echo "$$ $child $(cat "$1.third" 2>/dev/null)" > "$1.part"; mv "$1.part" "$1"; wait
"""


def program_with_a_child(kind: str, pids: Path) -> list[str]:
    third = "yes" if "third" in CHILDREN[kind] else ""
    return ["sh", "-c", f"{CHILDREN[kind]} child=$!; {WRITE_THE_NUMBERS}", "sh", str(pids), third]


@linux_only
@pytest.mark.parametrize("child", CHILDREN)
def test_an_interrupt_ends_the_running_program_and_everything_it_started(tmp_path: Path, child: str) -> None:
    """The program runs in a session of its own, so a stop request reaches only the installer. If the program went on,
    the roll-back would try to unmount a disk that is still being written to."""
    started = tmp_path / "pids"

    def stop_when_it_runs() -> None:
        pids_written_to(started)
        signal.pthread_kill(threading.main_thread().ident or 0, signal.SIGUSR1)

    def interrupt(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt("signal 10")

    previous = signal.signal(signal.SIGUSR1, interrupt)
    try:
        threading.Thread(target=stop_when_it_runs, daemon=True).start()
        with pytest.raises(KeyboardInterrupt, match="signal 10"):
            SubprocessRunner().run(program_with_a_child(child, started), timeout=60)
    finally:
        signal.signal(signal.SIGUSR1, previous)
    assert [pid for pid in pids_written_to(started) if is_running(pid)] == []


@linux_only
@pytest.mark.parametrize("child", CHILDREN)
def test_a_timeout_ends_everything_the_program_started(tmp_path: Path, child: str) -> None:
    # On a busy machine the first limit may be over before the program has started the others.
    for limit in (2, 8, HANG_TIMEOUT):
        started = tmp_path / f"pids-{limit:g}"
        with pytest.raises(CommandTimeout):
            SubprocessRunner().run(program_with_a_child(child, started), timeout=limit)
        if started.exists():
            break
    assert [pid for pid in pids_written_to(started) if is_running(pid)] == []


class Machine:
    """The processes of a pretended machine. A killed one is gone only after it was looked at ``slow`` more times."""

    def __init__(self, *processes: tuple[int, int, int], slow: int = 0) -> None:
        self.processes = [runner_module._Process(*numbers) for numbers in processes]
        self.slow, self.now, self.dying = slow, 0.0, False
        self.killed: set[int] = set()

    def running(self) -> list[runner_module._Process]:
        if self.dying:
            self.slow -= 1
            if self.slow < 0:
                self.processes = [process for process in self.processes if process.pid not in self.killed]
        return list(self.processes)

    def kill(self, pid: int, _signal: int) -> None:
        self.dying = True
        self.killed.add(pid)

    def kill_group(self, leader: int, _signal: int) -> None:
        """The parents die first: from now on nothing shows who started the others."""
        self.kill(leader, _signal)
        self.processes = [
            runner_module._Process(process.pid, 1 if process.parent == leader else process.parent, process.session)
            for process in self.processes
        ]

    def wait(self, seconds: float) -> None:
        self.now += seconds


def on(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> Machine:
    monkeypatch.setattr(runner_module, "_running_processes", machine.running)
    monkeypatch.setattr(runner_module.os, "killpg", machine.kill_group, raising=False)
    monkeypatch.setattr(runner_module.os, "kill", machine.kill)
    monkeypatch.setattr(runner_module.signal, "SIGKILL", 9, raising=False)
    monkeypatch.setattr(runner_module.time, "monotonic", lambda: machine.now)
    monkeypatch.setattr(runner_module.time, "sleep", machine.wait)
    return machine


# pid, parent, session: the installer (50) runs a tool (100), which started one program in its own session (101) and one
# in another (200); that one started a third session (300). 60 and 900 have nothing to do with it.
FAMILY = ((50, 1, 50), (60, 50, 50), (100, 50, 100), (101, 100, 100), (200, 100, 200), (300, 200, 300), (900, 1, 900))


def test_all_of_the_family_is_killed_and_nobody_else(monkeypatch: pytest.MonkeyPatch) -> None:
    machine = on(Machine(*FAMILY), monkeypatch)
    assert runner_module._kill_family(100, deadline=30) == []
    assert machine.killed == {100, 101, 200, 300}
    assert [process.pid for process in machine.processes] == [50, 60, 900]


def test_it_is_not_over_before_the_last_of_them_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    """A killed program that is writing to the disk is still there for a while, and so is what it has mounted open."""
    machine = on(Machine(*FAMILY, slow=40), monkeypatch)
    assert runner_module._kill_family(100, deadline=30) == []
    assert machine.slow < 0 and machine.now > 1, "it came back while they were still running"


def test_what_does_not_go_away_is_named_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    machine = on(Machine(*FAMILY, slow=1_000_000), monkeypatch)
    assert runner_module._kill_family(100, deadline=30) == [100, 101, 200, 300]
    assert 30 <= machine.now < 31


@linux_only
def test_a_process_is_recognised_whatever_its_name_is(tmp_path: Path) -> None:
    program = tmp_path / "x) Z 1 1 (y"  # as /proc shows it: "pid (x) Z 1 1 (y) S parent group session"
    shutil.copy("/bin/sleep", program)
    child = subprocess.Popen([program, "4321"], start_new_session=True)  # noqa: S603 - a copy of sleep
    try:
        assert runner_module._Process(child.pid, os.getpid(), child.pid) in runner_module._running_processes()
        child.kill()
        while is_running(child.pid):
            time.sleep(0.01)
        assert child.pid not in [process.pid for process in runner_module._running_processes()], "ended: not counted"
    finally:
        child.kill()
        child.wait()


def test_a_killed_program_that_will_not_go_away_is_logged_and_not_waited_for_for_ever(
    log_buffer: io.StringIO, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Stuck:
        pid, stdin, stderr = 4242, None, io.BytesIO()

        class stdout:
            @staticmethod
            def close() -> None:
                raise BrokenPipeError

        def kill(self) -> None: ...

        def wait(self, timeout: float) -> int:
            raise subprocess.TimeoutExpired("tool", timeout)

    monkeypatch.setattr(runner_module.os, "killpg", lambda _pid, _signal: None, raising=False)
    process = Stuck()
    SubprocessRunner._end(process)  # type: ignore[arg-type]
    assert "still there" in log_buffer.getvalue() and "4242" in log_buffer.getvalue()
    assert process.stderr.closed, "the pipes are released even then"


# ------------------------------------------------------------------------------------------------------- the launcher
def test_the_launcher_streams_lines_as_they_are_written_and_reports_the_exit_status(tmp_path) -> None:
    code = "import sys; print('one'); print('two', flush=True); sys.exit(3)"
    child = SubprocessLauncher().spawn([sys.executable, "-c", code], stdin=b"", cwd=str(tmp_path))
    assert list(child.lines()) == ["one", "two"]
    assert child.wait() == 3


def test_the_launcher_gives_the_child_exactly_the_bytes_as_its_whole_standard_input(tmp_path) -> None:
    code = "import sys; print(repr(sys.stdin.buffer.read()))"
    child = SubprocessLauncher().spawn([sys.executable, "-c", code], stdin=b"pass phrase\n", cwd=str(tmp_path))
    assert list(child.lines()) == [repr(b"pass phrase\n")]
    assert child.wait() == 0


def test_the_launcher_starts_the_child_in_the_given_directory(tmp_path) -> None:
    code = "import os; print(os.getcwd())"
    child = SubprocessLauncher().spawn([sys.executable, "-c", code], stdin=b"", cwd=str(tmp_path))
    assert os.path.realpath(next(child.lines())) == os.path.realpath(tmp_path)
    child.wait()


def test_a_line_longer_than_the_limit_is_dropped_and_the_stream_goes_on(tmp_path) -> None:
    code = "import sys; sys.stdout.write('x' * 200_000 + chr(10) + 'after' + chr(10))"
    child = SubprocessLauncher().spawn([sys.executable, "-c", code], stdin=b"", cwd=str(tmp_path))
    assert list(child.lines()) == ["after"]
    child.wait()


def test_a_program_that_cannot_start_raises_oserror(tmp_path) -> None:
    with pytest.raises(OSError):
        SubprocessLauncher().spawn(["definitely-not-installed-tool-xyz"], stdin=b"", cwd=str(tmp_path))


@posix_only
def test_the_launcher_gives_the_child_only_the_built_environment(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("PAI_SECRET_FOR_TEST", SECRET)
    child = SubprocessLauncher().spawn(["env"], stdin=b"", cwd=str(tmp_path))
    output = "\n".join(child.lines())
    child.wait()
    assert SECRET not in output and f"PATH={BASE_ENVIRONMENT['PATH']}" in output


def test_a_launched_program_can_be_stopped_and_reports_that_it_was_stopped(tmp_path) -> None:
    child = SubprocessLauncher().spawn(
        [sys.executable, "-c", "import time; time.sleep(60)"], stdin=b"", cwd=str(tmp_path)
    )
    child.terminate()
    assert child.wait() != 0


def test_stopping_a_program_that_has_already_exited_is_harmless(tmp_path) -> None:
    child = SubprocessLauncher().spawn([sys.executable, "-c", "pass"], stdin=b"", cwd=str(tmp_path))
    assert child.wait() == 0
    child.terminate()


def test_a_program_that_was_collected_is_never_signalled(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its process number is free again: a signal could reach a stranger, and the helper runs as root."""
    child = SubprocessLauncher().spawn([sys.executable, "-c", "pass"], stdin=b"", cwd=str(tmp_path))
    child.wait()
    signalled: list[int] = []
    monkeypatch.setattr(runner_module.os, "killpg", lambda pid, _signal: signalled.append(pid), raising=False)
    monkeypatch.setattr(child._process, "terminate", lambda: signalled.append(-1))  # type: ignore[attr-defined]
    child.terminate()
    assert signalled == []


def test_a_program_that_closes_its_input_at_once_is_reported_as_one_that_cannot_start(tmp_path) -> None:
    class RefusesInput:
        class stdin:
            @staticmethod
            def write(_data: bytes) -> None:
                raise BrokenPipeError

        ended: list[str] = []  # noqa: RUF012 - one instance, one test

        def kill(self) -> None:
            self.ended.append("killed")

        def wait(self) -> int:
            self.ended.append("collected")
            return -9

    program = RefusesInput()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runner_module.subprocess, "Popen", lambda *_args, **_kwargs: program)
        with pytest.raises(OSError):
            SubprocessLauncher().spawn(["engine"], stdin=b"secret\n", cwd=str(tmp_path))
    assert program.ended == ["killed", "collected"], "nothing may be left running"

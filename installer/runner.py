"""The one way the installer runs a program.

``Runner`` is the seam tests replace: ``run`` takes an argument *list* (never a shell string), a timeout, and optional
bytes for standard input. ``SubprocessRunner`` is the real one; its environment is built from scratch, so nothing the
installer was started with (and no secret) is inherited. ``Commander`` wraps a runner with the rules every step
shares: argument validation, logging, redaction of whatever is logged or raised, and failing on a non-zero status.

Secrets reach a program only as ``stdin``. They are never in ``argv`` (visible in ``ps``) or in the environment.
``Launcher`` is the same idea for a program that runs for a long time and is watched while it does: the install
helper starts the engine through it and reads its progress events as they are written.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shlex
import signal
import subprocess
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Protocol

from installer.errors import CommandError, CommandTimeout
from installer.log import LOGGER_NAME, redact
from installer.secret import Secret

SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
BASE_ENVIRONMENT: Mapping[str, str] = {"PATH": SAFE_PATH, "LC_ALL": "C", "LANG": "C"}
# The only variables a step may add. A whitelist, so a secret cannot be passed through the environment by mistake.
ALLOWED_EXTRA_ENVIRONMENT = frozenset({"DEBIAN_FRONTEND"})
_ERROR_TAIL_CHARS = 800
# How long to wait for killed programs to be gone. One that is in the middle of disk I/O ends only when that is done.
_KILL_WAIT_SECONDS = 30.0
_KILL_POLL_SECONDS = 0.05

log = logging.getLogger(f"{LOGGER_NAME}.runner")


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


class Runner(Protocol):
    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float,
        stdin: bytes | None = None,
        extra_env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        """Run ``argv`` and return its result whatever the exit status. Raises ``CommandTimeout`` on timeout.

        However it ends (a timeout, an interrupt), the program is no longer running when this returns or raises: the
        caller goes on to undo what the program was working on."""
        ...


def build_environment(extra_env: Mapping[str, str] | None = None) -> dict[str, str]:
    environment = dict(BASE_ENVIRONMENT)
    for name, value in (extra_env or {}).items():
        if name not in ALLOWED_EXTRA_ENVIRONMENT:
            raise ValueError(f"environment variable {name!r} is not allowed")
        environment[name] = value
    return environment


@dataclass(frozen=True)
class _Process:
    pid: int
    parent: int
    session: int


def _running_processes() -> list[_Process]:
    """Every process that still does something: one that has ended and only waits to be collected is left out.

    Empty on a system without /proc (a developer's machine that is not Linux).
    """
    found = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            text = stat.read_text(encoding="utf-8", errors="replace")
        except OSError:  # it ended while it was looked at
            continue
        # "pid (name) state parent group session ...": the name may itself hold spaces and brackets.
        state, parent, _group, session = text.rpartition(")")[2].split()[:4]
        if state not in "ZX":
            found.append(_Process(int(stat.parent.name), int(parent), int(session)))
    return found


def _sessions_of(leader: int) -> set[int]:
    """The session a program leads, and every session begun by something it started."""
    processes = _running_processes()
    family, sessions = {leader}, {leader}
    while found := [process for process in processes if process.parent in family and process.pid not in family]:
        family.update(process.pid for process in found)
        sessions.update(process.session for process in found)
    return sessions


def _kill_family(leader: int, deadline: float) -> list[int]:
    """Kill a program and everything it started, and wait until all of it is gone. Returns what is left at the deadline.

    Its process group is not all of it: a program may start another one in a session of its own, as apt-get does with
    dpkg. And a killed program is not gone at once: until it is, it may still write to the disk that the roll-back is
    about to release.
    """
    sessions = _sessions_of(leader)  # before anything is killed: a dead parent no longer shows whom it had started
    with contextlib.suppress(ProcessLookupError):
        os.killpg(leader, signal.SIGKILL)
    while left := [process.pid for process in _running_processes() if process.session in sessions]:
        if time.monotonic() >= deadline:
            break
        for pid in left:
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
        time.sleep(_KILL_POLL_SECONDS)
    return left


class SubprocessRunner:
    """Runs real programs. No shell, an explicit environment, standard input only from the bytes given."""

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float,
        stdin: bytes | None = None,
        extra_env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        try:
            process = subprocess.Popen(  # noqa: S603 - argv is a validated list and shell=False
                list(argv),
                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=build_environment(extra_env),
                start_new_session=os.name == "posix",  # so everything it starts can be found and ended with it
            )
        except FileNotFoundError:
            return CommandResult(127, "", f"{argv[0]}: command not found")
        try:
            out, err = process.communicate(stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            self._end(process)
            raise CommandTimeout(f"{argv[0]} timed out after {timeout:g} s", argv) from None
        except BaseException:  # a request to stop: the program has its own session, so nobody else tells it
            self._end(process)
            raise
        return CommandResult(
            process.returncode, out.decode("utf-8", errors="replace"), err.decode("utf-8", errors="replace")
        )

    @staticmethod
    def _end(process: subprocess.Popen[bytes]) -> None:
        """Kill the program and everything it started, wait until it is gone, and release its pipes."""
        deadline = time.monotonic() + _KILL_WAIT_SECONDS
        left: list[int] = []
        if os.name == "posix":
            left = _kill_family(process.pid, deadline)
        else:
            process.kill()
        try:
            process.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            left = left or [process.pid]
        if left:
            log.error("killed programs (pids %s) are still there after %g s", left, _KILL_WAIT_SECONDS)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                with contextlib.suppress(OSError):  # input it never read cannot be flushed any more
                    stream.close()


_MAX_STREAMED_LINE_BYTES = 64 * 1024


class Spawned(Protocol):
    """A program that was started and is being watched while it runs."""

    def lines(self) -> Iterator[str]:
        """Its standard output, one line at a time (without the newline), until it closes the stream."""
        ...

    def wait(self) -> int:
        """Block until it exits and return its exit status."""
        ...

    def terminate(self) -> None:
        """Ask it to stop. Does nothing if it has already exited."""
        ...


class Launcher(Protocol):
    """The seam for programs that run for a long time and are watched while they do (the install helper's engine)."""

    def spawn(self, argv: Sequence[str], *, stdin: bytes, cwd: str) -> Spawned:
        """Start ``argv`` in ``cwd`` with ``stdin`` as its whole standard input. ``OSError`` if it cannot start."""
        ...


class _SpawnedProcess:
    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self._process = process

    def lines(self) -> Iterator[str]:
        stream = self._process.stdout
        if stream is None:
            return
        while True:
            raw = stream.readline(_MAX_STREAMED_LINE_BYTES + 1)
            if not raw:
                return
            if len(raw) > _MAX_STREAMED_LINE_BYTES and not raw.endswith(b"\n"):
                self._skip_rest_of_line(stream)
                continue  # a line this long is not one of ours: dropped, never buffered whole
            yield raw.decode("utf-8", errors="replace").rstrip("\r\n")

    @staticmethod
    def _skip_rest_of_line(stream: IO[bytes]) -> None:
        while (chunk := stream.readline(_MAX_STREAMED_LINE_BYTES)) and not chunk.endswith(b"\n"):
            pass

    def wait(self) -> int:
        return self._process.wait()

    def terminate(self) -> None:
        if self._process.poll() is not None:
            return  # gone and reaped: its number may belong to somebody else by now
        if os.name == "posix":
            # The engine's own group. A tool the engine is running is in a session of its own; the engine ends that one
            # when it is told to stop (SubprocessRunner).
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self._process.pid, signal.SIGTERM)
        else:
            self._process.terminate()


class SubprocessLauncher:
    """Starts real programs as ``SubprocessRunner`` runs them: no shell, a built environment, input from bytes only.

    Standard error is inherited, so the program's own log reaches the journal of whoever started it.
    """

    def spawn(self, argv: Sequence[str], *, stdin: bytes, cwd: str) -> Spawned:
        process = subprocess.Popen(  # noqa: S603 - argv is a list built by the caller and shell=False
            list(argv),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None,
            cwd=cwd,
            env=build_environment(),
            start_new_session=os.name == "posix",
        )
        try:
            assert process.stdin is not None  # noqa: S101 - narrowing: stdin=PIPE above
            process.stdin.write(stdin)  # at most a few hundred bytes: far below the pipe buffer, so it cannot block
            process.stdin.close()
        except BaseException:
            process.kill()
            process.wait()
            raise
        return _SpawnedProcess(process)


class Commander:
    """What the steps call: validates, logs and checks every command, on top of any ``Runner``."""

    def __init__(self, runner: Runner) -> None:
        self._runner = runner

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float,
        stdin: Secret | bytes | None = None,
        check: bool = True,
        extra_env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        """Run ``argv``. With ``check`` a non-zero status raises ``CommandError``. The result is the raw output:
        callers parse it, and only what is logged or raised here is redacted."""
        if isinstance(argv, str) or not argv or not all(isinstance(part, str) and "\0" not in part for part in argv):
            raise TypeError("a command is a non-empty list of strings without NUL, never a shell string")
        if extra_env:
            build_environment(extra_env)  # fail early on a variable that is not allowed
        data = stdin.reveal_bytes() if isinstance(stdin, Secret) else stdin
        log.info("run: %s%s", shlex.join(argv), f" (stdin: {len(data)} bytes)" if data is not None else "")
        result = self._runner.run(list(argv), timeout=timeout, stdin=data, extra_env=extra_env)
        if check and result.returncode != 0:
            detail = redact((result.stderr.strip() or result.stdout.strip())[-_ERROR_TAIL_CHARS:])
            raise CommandError(
                f"{argv[0]} failed (exit {result.returncode}){': ' + detail if detail else ''}",
                argv,
                result.returncode,
            )
        return result

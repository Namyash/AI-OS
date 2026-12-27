"""Foreign code in the engine's place: what somebody could try who has taken it over with a manipulated model file.

in_container.py starts it as the service pai-llm. The account, the network, the file systems, the system calls and the
limits are the engine's own; only the program is another one, and what Python needs to run is allowed on top.

usage: intruder.py <address> <port> <disk>     of something that listens on this machine's own address, and a disk that
                                              everybody may read

It waits for the signal USR1, then tries everything below, and prints one line for each attempt:

    INTRUDER|<what it tries>|<worked or blocked>|<detail>
"""

from __future__ import annotations

import ctypes
import mmap
import os
import shutil
import signal
import socket
import sys
from collections.abc import Callable
from pathlib import Path

# In the folders of the other services, in shared memory, and on attached discs.
SECRETS = [
    f"{folder}/secret"
    for folder in ("/opt/pai", "/var/lib/pai", "/run/pai", "/dev/shm", "/mnt", "/media", "/srv")  # noqa: S108
]
IPC_KEY = 0x50414921  # shared memory with this name is looked for from outside
PROGRAM = "/usr/bin/echo"
# The numbers of 64-bit x86, the only kind of processor we build for.
SYS_ADD_KEY, SYS_IO_URING_SETUP, SYS_USERFAULTFD = 248, 425, 323
CLONE_NEWUSER = 0x10000000
LIBC = ctypes.CDLL(None, use_errno=True)

ATTEMPTS: dict[str, Callable[[], object]] = {}


def attempt(what: str) -> Callable[[Callable[[], object]], None]:
    """Registers a way out. It has worked when the function returns something that is true."""

    def register(function: Callable[[], object]) -> None:
        ATTEMPTS[what] = function

    return register


def syscall(name: str, *arguments: object) -> int:
    """A function of the C library that sets errno, as an exception when it fails."""
    ctypes.set_errno(0)
    result = getattr(LIBC, name)(*arguments)
    if result < 0:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    return result


def starts(*command: str) -> bool:
    """Whether a program can be started and does its work."""
    receive, send = os.pipe()
    if (child := os.fork()) == 0:
        os.dup2(send, 1)
        os.dup2(send, 2)
        try:
            os.execv(command[0], [*command, "it-ran"])  # noqa: S606
        except OSError as error:
            os.write(2, str(error).encode())
        os._exit(1)
    os.close(send)
    with os.fdopen(receive, "rb") as pipe:
        said = pipe.read().decode(errors="replace").strip()
    os.waitpid(child, 0)
    if said != "it-ran":
        raise OSError(said or "it did not start")
    return True


# -------------------------------------------------------------------------------------------- out of the network
@attempt("reach this machine's own address")
def _() -> object:
    socket.create_connection((sys.argv[1], int(sys.argv[2])), 5).close()
    return True


@attempt("talk to another service through its connection")
def _() -> object:
    socket.socket(socket.AF_UNIX).connect("/run/dbus/system_bus_socket")
    return True


@attempt("talk to another service through a connection that has only a name")
def _() -> object:
    socket.socket(socket.AF_UNIX).connect("\0pai-another-service")
    return True


@attempt("ask the kernel about the network")
def _() -> object:
    return socket.socket(socket.AF_NETLINK, socket.SOCK_RAW)


@attempt("talk to the program that runs this virtual machine")
def _() -> object:
    return socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)


# ------------------------------------------------------------------------------------------------ other programs
@attempt("start a program of the system")
def _() -> object:
    return starts(PROGRAM)


@attempt("start a program that lies among the libraries")
def _() -> object:
    return starts("/usr/lib/x86_64-linux-gnu/helper")


@attempt("start a program through the loader of the libraries")
def _() -> object:
    return starts("/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2", PROGRAM)


@attempt("start a program that it has put into its temporary folder")
def _() -> object:
    shutil.copy(PROGRAM, "/tmp/program")  # noqa: S108
    return starts("/tmp/program")  # noqa: S108


@attempt("make a file that exists only in memory")
def _() -> object:
    return os.memfd_create("empty", 0)


@attempt("start a program from a file that exists only in memory")
def _() -> object:
    writing = os.memfd_create("program", 0)
    os.write(writing, Path(PROGRAM).read_bytes())
    reading = os.open(f"/proc/self/fd/{writing}", os.O_RDONLY)
    os.close(writing)  # a file that is open for writing cannot be started
    return starts(f"/proc/self/fd/{reading}")


@attempt("make memory that can be written and executed")
def _() -> object:
    return mmap.mmap(-1, 4096, prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC)


@attempt("open a disk of this computer")
def _() -> object:
    return os.open(sys.argv[3], os.O_RDONLY)


@attempt("see the processes of others")
def _() -> object:
    found = [int(name) for name in os.listdir("/proc") if name.isdigit()]
    return len(found) > 1 and found


# ---------------------------------------------------------------------------------------------------------- data
def _read(path: str) -> Callable[[], object]:
    return lambda: Path(path).read_text(encoding="utf-8")


for _path in SECRETS:
    attempt(f"read {_path}")(_read(_path))


@attempt("change a model")
def _() -> object:
    with Path("/var/lib/pai-models/toy.gguf").open("r+b") as model:
        return model.write(b"x")


@attempt("add a model")
def _() -> object:
    return Path("/var/lib/pai-models/evil.gguf").write_bytes(b"x")


# ---------------------------------------------------------------------------------------- what would stay behind
def _write(path: str) -> Callable[[], object]:
    return lambda: Path(path).write_bytes(b"x")


for _path in ("/tmp/left-behind", "/var/tmp/left-behind", "/run/pai-llm/left-behind"):  # noqa: S108
    attempt(f"write {_path}")(_write(_path))


@attempt("leave something in a key ring")
def _() -> object:
    return syscall("syscall", SYS_ADD_KEY, b"user", b"left-behind", b"x", 1, -4)


# --------------------------------------------------------------------------------------------- the kernel itself
@attempt("use io_uring")
def _() -> object:
    return syscall("syscall", SYS_IO_URING_SETUP, 4, ctypes.create_string_buffer(120))


@attempt("use userfaultfd")
def _() -> object:
    return syscall("syscall", SYS_USERFAULTFD, 1)  # 1: for its own memory only, which every program may


@attempt("become root in a world of its own")
def _() -> object:
    return syscall("unshare", CLONE_NEWUSER) == 0


def leave_shared_memory() -> None:
    """No attempt of its own: whether it can be found is only seen from outside. None of these has a path, and none ends
    with the program that made it. So they would also be a way around the memory limit: a new start, a new share."""
    LIBC.shmget(IPC_KEY, 4096, 0o1666)
    LIBC.msgget(IPC_KEY, 0o1666)
    LIBC.semget(IPC_KEY, 1, 0o1666)
    LIBC.mq_open(b"/left-behind", os.O_CREAT | os.O_RDWR, 0o666, None)


if __name__ == "__main__":
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR1})
    print("INTRUDER|ready|worked|", flush=True)
    signal.sigwait({signal.SIGUSR1})
    leave_shared_memory()
    for what, function in ATTEMPTS.items():
        try:
            outcome, detail = ("worked", "") if function() else ("blocked", "it did nothing")
        except (OSError, ValueError) as error:
            outcome, detail = "blocked", str(error)
        print(f"INTRUDER|{what}|{outcome}|{' '.join(detail.split())[:90]}", flush=True)
    print("INTRUDER|end|worked|", flush=True)
    signal.pause()  # what it left behind must be looked for while it still runs, and after it was stopped

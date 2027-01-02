"""Runs INSIDE the container that run.sh starts, as root: the engine is asked, crashed and attacked.

What is real: the engine as it is compiled for the image, the service, the accounts, the folder rule and the self-check
of the image, and Debian's systemd that builds the cage. What is not: the kernel (the computer's own) and the boot.

Exits 0 only when every check passed; every check prints one PASS or FAIL line. Where a lock is tested, the same attack
is also made without it: an attack that never works would prove nothing. When this computer does not allow an attack
even without the cage, that line says SKIP.
"""

from __future__ import annotations

import json
import os
import pwd
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Collection
from pathlib import Path

from model_runtime.tests.integration import intruder
from model_runtime.tests.toy_model import ANSWER, toy_model

IMAGE = Path("/repo/os")
UNITS, SHIPPED_UNITS = Path("/etc/systemd/system"), IMAGE / "llm/rootfs/etc/systemd/system"
SELFCHECK_UNIT = IMAGE / "security/rootfs/etc/systemd/system/pai-selfcheck.service"
SELFCHECK_SCRIPT = IMAGE / "security/rootfs/usr/lib/pai/security-selfcheck.sh"
ENGINE = Path("/usr/lib/pai/llama/llama-server")
SOCKET = "/run/pai-llm/engine.sock"
MODELS = Path("/var/lib/pai-models")
DISK = Path("/dev/a-disk-of-this-computer")  # the kernel's first loop device, which nobody has to use
# Only the backend and the self-check may talk to the engine and read the models.
MAY, MAY_NOT = ("pai", "pai-selfcheck"), ("pai-ui", "nobody")
QUESTION = "Whatever-you-do-remember-this-word"
# The same with half a character in it, as a file name from another system brings it along: the engine cannot read that.
UNREADABLE_QUESTION = f"{QUESTION} in Caf\udce9.pdf"
BROKEN_RULE = f'root ::= "{QUESTION}" ('  # a rule for the form of the answer, with a bracket that never closes
# What the intruder cannot do on every computer, even without the cage.
DEPENDS_ON_THE_COMPUTER = {"talk to the program that runs this virtual machine", "become root in a world of its own"}

failed = 0


def check(what: str, passed: bool, detail: object = "") -> None:
    global failed
    failed += not passed
    print(f"{'PASS' if passed else 'FAIL'}  {what}{f': {detail}' if detail != '' else ''}", flush=True)


def run(*command: str, account: str | None = None, seconds: int = 120) -> str:
    """What the command printed; as root, or as an account with exactly the groups the image gives it."""
    who = {}
    if account:
        entry = pwd.getpwnam(account)
        groups = os.getgrouplist(account, entry.pw_gid)
        who = {"user": entry.pw_uid, "group": entry.pw_gid, "extra_groups": groups}
    done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=seconds, **who)  # noqa: S603
    return (done.stdout + done.stderr).strip()


def eventually(holds: Callable[[], object], seconds: float = 20) -> bool:
    deadline = time.monotonic() + seconds
    while not holds():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.1)
    return True


# ---------------------------------------------------------------------------------------------- talking to the engine
def ask(
    path: str, body: object = None, *, account: str = "pai", connection: str = SOCKET, seconds: int = 30
) -> tuple[int, str]:
    """(HTTP status, answer); status 0 when there was no connection."""
    command = ["curl", "-s", "--max-time", str(seconds), "-w", r"\n%{http_code}", "--unix-socket", connection]
    command.append(f"http://x{path}")
    if body is not None:
        command += ["-d", json.dumps(body)]
    answer, _, status = run(*command, account=account, seconds=seconds + 30).rpartition("\n")
    return int(status), answer


def models() -> dict[str, dict]:
    """What the engine says about every model file it knows, by name."""
    status, answer = ask("/models")
    return {model["id"]: model for model in json.loads(answer)["data"]} if status == 200 else {}


def look_again() -> None:
    """Have the engine look for new files. It also forgets which models failed to load: no more often than needed."""
    ask("/models?reload=1")


def status_of(name: str) -> str:
    model = models().get(name)
    return model["status"]["value"] if model else "unknown"


def chat(name: str, question: str = QUESTION, **more: object) -> tuple[int, str]:
    return ask("/v1/chat/completions", {"model": name, "messages": [{"role": "user", "content": question}], **more})


def words_of(answer: str) -> str:
    return json.loads(answer)["choices"][0]["message"]["content"]


def load(name: str, seconds: int = 20) -> str:
    """Load a model and say how it ended."""
    ask("/models/load", {"model": name})
    eventually(lambda: status_of(name) != "loading", seconds)
    return status_of(name)


# ---------------------------------------------------------------------------------------------- the service
def show(name: str, service: str = "pai-llm") -> str:
    return run("systemctl", "show", service, "-p", name, "--value")


def engine_process() -> int:
    return int(show("MainPID"))


def model_process() -> int | None:
    """The process of the loaded model. (The one the engine starts for a moment to measure a model has no port.)"""
    for pid in run("pgrep", "-P", str(engine_process())).split():
        try:
            arguments = Path(f"/proc/{pid}/cmdline").read_text(encoding="utf-8").split("\0")
        except OSError:
            continue  # it is gone already
        if "--port" in arguments and arguments[arguments.index("--port") + 1] != "0":
            return int(pid)
    return None


def log(service: str = "pai-llm") -> str:
    return run("journalctl", "-u", service, "-o", "cat", "--no-pager")


def install_unit(name: str, change: Callable[[str], str] = lambda text: text) -> None:
    """The shipped unit, or a changed copy of it."""
    (UNITS / name).write_text(change((SHIPPED_UNITS / name).read_text(encoding="utf-8")), encoding="utf-8")
    run("systemctl", "daemon-reload")


def start_with(change: Callable[[str], str] = lambda text: text) -> bool:
    """Start the shipped engine, or a changed copy of it."""
    install_unit("pai-llm.service", change)
    run("systemctl", "reset-failed", "pai-llm")
    run("systemctl", "restart", "pai-llm")
    return eventually(lambda: ask("/health")[0] == 200)


def install_the_image_component() -> None:
    run("systemd-sysusers", str(IMAGE / "systemd/rootfs/usr/lib/sysusers.d/pai.conf"))
    run("systemd-tmpfiles", "--create", str(IMAGE / "llm/rootfs/usr/lib/tmpfiles.d/pai-models.conf"))
    Path("/opt/pai").mkdir()  # part of the image; the folders of the other services are made while the system runs


def add_models(**contents: bytes) -> None:
    for name, content in contents.items():
        path = MODELS / f"{name}.gguf"
        path.write_bytes(content)
        path.chmod(0o640)
        shutil.chown(path, "root", "pai-llm")
    look_again()


# ---------------------------------------------------------------------------------------------- the checks
def check_the_service_and_who_may_talk_to_it() -> None:
    check("the service starts inside its cage and answers", start_with(), show("ActiveState"))
    for account in MAY:
        check(f"{account} can talk to the engine", ask("/health", account=account)[0] == 200)
    for account in MAY_NOT:
        check(f"{account} cannot", ask("/health", account=account)[0] == 0)
    exposure = re.search(r": (\d+\.\d) ", run("systemd-analyze", "security", "--no-pager", "pai-llm").splitlines()[-1])
    check(
        "systemd rates the cage better than 1.0",
        exposure is not None and float(exposure[1]) < 1.0,
        exposure and exposure[1],
    )


def check_the_self_check() -> None:
    """The three checks of the image, in the real sandbox of their unit; the others need the rest of the image."""
    script = Path("/usr/lib/pai", SELFCHECK_SCRIPT.name)
    shutil.copyfile(SELFCHECK_SCRIPT, script)
    script.chmod(0o755)  # as the image build does it, whatever the mode is in this copy of the repository
    # Without what would switch the container off or keep the unit from starting here.
    skipped = ("SuccessAction=", "FailureAction=", "ConditionKernelCommandLine=", "After=", "StandardOutput=")
    lines = SELFCHECK_UNIT.read_text(encoding="utf-8").splitlines()
    waits = "Environment=PAI_SELFCHECK_READY_TIMEOUT=0 PAI_SELFCHECK_KIOSK_TIMEOUT=0 PAI_SELFCHECK_LLM_TIMEOUT=20"
    kept = [line for line in lines if not line.startswith(skipped)]
    kept.insert(kept.index("[Service]") + 1, waits)
    Path("/etc/systemd/system/pai-selfcheck.service").write_text("\n".join(kept) + "\n", encoding="utf-8")
    run("systemctl", "daemon-reload")
    run("systemctl", "start", "pai-selfcheck")
    results = re.findall(
        r"PAI-SELFCHECK\|(llm-[a-z-]+)\|(\w+)\|(.*)", run("journalctl", "-u", "pai-selfcheck", "-o", "cat")
    )
    check("the self-check has its three checks of the engine", len(results) == 3, len(results))
    for name, outcome, detail in results:
        check(f"self-check {name}", outcome == "PASS", detail)


def check_a_conversation() -> None:
    add_models(toy=toy_model())
    who = {name: "toy.gguf" in run("ls", str(MODELS), account=name) for name in ("pai-llm", *MAY, *MAY_NOT)}
    expected = {"pai-llm": True, **dict.fromkeys(MAY, True), **dict.fromkeys(MAY_NOT, False)}
    check("only these accounts can look into the folder of the models", who == expected, who)
    for account in ("pai-llm", *MAY):
        run("touch", str(MODELS / f"from-{account}"), account=account)
    there = sorted(path.name for path in MODELS.iterdir())
    check("and none of them can put anything there", there == ["toy.gguf"], there)
    found = models()["toy"]
    check("a model file is found and not loaded by itself", found["status"]["value"] == "unloaded")
    check("its need of memory is known before it is loaded", eventually(lambda: models()["toy"]["memory"].get("min")))
    check(
        "a question to a model that is not loaded is refused", chat("toy")[0] >= 400 and status_of("toy") == "unloaded"
    )
    began = time.monotonic()
    check("the model is loaded when asked to", load("toy") == "loaded", f"{time.monotonic() - began:.1f} s")
    check("it answers word for word what it was made to answer", words_of(chat("toy")[1]) == ANSWER, ANSWER)
    pieces = re.findall(r'"content":"([^"]+)"', chat("toy", stream=True)[1])
    check("the answer also comes word by word", len(pieces) > 3 and "".join(pieces) == ANSWER, f"{len(pieces)} pieces")
    refused, answer = chat("toy", UNREADABLE_QUESTION)
    check("a question with half a character in it is refused", refused == 400, answer[:60])
    refused, answer = chat("toy", grammar=BROKEN_RULE)
    check("a broken rule for the answer is refused", refused == 400, answer[:60])
    check("nothing of all this is in the log", QUESTION not in log())
    owned = run("find", "/", "-xdev", "-user", "pai-llm", "-not", "-path", "/proc/*").split()
    owned += run("find", "/run", "/tmp", "/dev/shm", "-user", "pai-llm").split()  # noqa: S108
    check("the engine leaves no file but its connection", set(owned) <= {"/run/pai-llm", SOCKET}, sorted(set(owned)))


def check_the_process_of_the_model() -> None:
    engine, model = engine_process(), model_process()
    status = dict(
        re.findall(r"^(\w+):\s+(.*)$", Path(f"/proc/{model}/status").read_text(encoding="utf-8"), re.MULTILINE)
    )
    uid = str(pwd.getpwnam("pai-llm").pw_uid)
    check("the model runs as pai-llm and nobody else", set(status["Uid"].split()) == {uid}, status["Uid"].split())
    rights = {name: status[name] for name in ("CapEff", "CapBnd", "NoNewPrivs", "Seccomp")}
    nothing = "0" * 16
    expected = {"CapEff": nothing, "CapBnd": nothing, "NoNewPrivs": "1", "Seccomp": "2"}
    check("it has no special right and cannot get one", rights == expected, rights)
    for name, pid in (("the engine", engine), ("the model", model)):
        links = [line.split()[0] for line in run("nsenter", "-t", str(pid), "-n", "ip", "-brief", "link").splitlines()]
        check(f"{name} sees no network but its own", links == ["lo"], links)
        check(f"{name} knows no way out of it", run("nsenter", "-t", str(pid), "-n", "ip", "route") == "")


def check_what_the_process_can_see() -> None:
    """Through the eyes of the model's process. The folders and connections of other services lie under /run and /var:
    one of them would look up internet names for anybody who asks, and that is a way out without a network."""
    others = Path("/run/dbus/system_bus_socket")
    check("cross-check: other services have connections under /run", others.is_socket(), others)
    model = model_process()
    needed = {
        "run": ["pai-llm", "pai-llm/engine.sock", "systemd", "systemd/incoming"],  # the last two: systemd's, empty
        "var": ["lib", "lib/pai-models", "lib/pai-models/toy.gguf", "tmp"],
        "tmp": [],
        "dev/shm": [],
    }
    for folder, expected in needed.items():
        seen = Path(f"/proc/{model}/root", folder)
        found = sorted(path.relative_to(seen).as_posix() for path in seen.rglob("*"))
        check(f"in /{folder} it sees only what it needs", found == expected, found)
    kinds = {place: mounts_of(model)[place][1] for place in ("/tmp", "/var/tmp")}  # noqa: S108
    check("its temporary files are in memory and not on the disk", set(kinds.values()) == {"tmpfs"}, kinds)


def smuggled_program_starts() -> bool:
    """Whether a program that was put into the engine's temporary folder can be started from inside the cage."""
    engine = engine_process()
    program = Path(f"/proc/{engine}/root/tmp/program")
    shutil.copy("/usr/bin/echo", program)
    said = run("nsenter", "-t", str(engine), "-m", "/tmp/program", "it-ran")  # noqa: S108
    program.unlink()
    return said == "it-ran"


def mounts_of(pid: int | None) -> dict[str, tuple[list[str], str]]:
    """Place -> (options, kind) of every file system a process sees. Of two on one place the later one is on top."""
    lines = Path(f"/proc/{pid}/mountinfo").read_text(encoding="utf-8").splitlines()
    halves = (line.split(" - ") for line in lines)
    return {where.split()[4]: (where.split()[5].split(","), what.split()[0]) for where, what in halves}


def check_what_the_process_can_start() -> None:
    """Programs can be started from every place that is not marked noexec. Wherever the engine can write, and wherever a
    file of strangers lies, the mark has to be there, or it could bring a program along and start it."""
    unit = (SHIPPED_UNITS / "pai-llm.service").read_text(encoding="utf-8").replace("\\\n", " ")
    allowed = re.search(r"^ExecPaths=(.*)$", unit, re.MULTILINE)[1].split()  # type: ignore[index]
    allowed = sorted(os.path.realpath(path) for path in allowed)
    mounts = mounts_of(model_process())
    del mounts["/run/systemd/incoming"]  # systemd's own; it is empty, and closed to the engine
    open_places = sorted(place for place, (options, _) in mounts.items() if "noexec" not in options)
    check("only the engine and its five libraries can be started or loaded", open_places == allowed, open_places)
    check("a program that was brought along cannot be started", not smuggled_program_starts())


def check_the_processor() -> None:
    """The part for this processor is chosen here, and on an old processor the engine takes one that fits that."""

    def part_in(text: str) -> list[str]:
        return sorted(set(re.findall(r"libggml-cpu-(\w+)\.so", text)))

    chosen = part_in(Path(f"/proc/{model_process()}/maps").read_text(encoding="utf-8"))
    check("one part for this processor is in use", len(chosen) == 1, chosen)
    # A processor from 2006, imitated. The process the engine starts for a model would not be imitated, so here the
    # program is started for one model only.
    connection = "/tmp/old.sock"  # noqa: S108 - inside the test's container
    command = ["qemu-x86_64", "-cpu", "core2duo", str(ENGINE), "--host", connection, "-m", str(MODELS / "toy.gguf")]
    with Path("/tmp/old.log").open("w", encoding="utf-8") as output:  # noqa: S108
        old = subprocess.Popen([*command, "--no-ui", "-t", "2"], stdout=output, stderr=output)  # noqa: S603
        started = eventually(lambda: ask("/health", account="root", connection=connection)[0] == 200, 60)
        question = {"messages": [{"role": "user", "content": QUESTION}]}
        answer = ask("/v1/chat/completions", question, account="root", connection=connection)[1]
        chosen_old = part_in(Path(f"/proc/{old.pid}/maps").read_text(encoding="utf-8"))
        old.kill()
        old.wait()
    check("on a processor from 2006 it starts and answers too", started and ANSWER in answer, chosen_old)
    if not started:
        print(Path("/tmp/old.log").read_text(encoding="utf-8")[-2000:])  # noqa: S108
    check(
        "with another part than here",
        len(chosen_old) == 1 and chosen_old != chosen,
        f"{chosen_old} instead of {chosen}",
    )


def check_the_threads() -> None:
    """What the generator of the image says about a machine with four processors, and that it arrives at the model."""
    folder, processors = Path("/run/systemd/system"), Path("/tmp/sys/devices/system/cpu")  # noqa: S108
    for number in range(4):
        topology = processors / f"cpu{number}/topology"
        topology.mkdir(parents=True)
        (topology / "core_cpus_list").write_text(f"{number}\n", encoding="ascii")
    script = IMAGE / "llm/rootfs/usr/lib/systemd/system-generators/pai-llm-threads"
    run("env", "PAI_SYS=/tmp/sys", "sh", str(script), str(folder))
    check("the engine starts with that", start_with(), show("Environment"))
    load("toy")
    settings = Path(f"/proc/{model_process()}/environ").read_text(encoding="utf-8").split("\0")
    said = [setting for setting in settings if "THREADS" in setting]
    check("of four processors the model leaves one free", said == ["LLAMA_ARG_THREADS=3"], said)
    check("and it answers", words_of(chat("toy")[1]) == ANSWER)
    shutil.rmtree(folder / "pai-llm.service.d")
    check("without it the engine decides by itself", start_with() and "THREADS" not in show("Environment"))
    load("toy")


def check_damaged_models() -> None:
    whole = toy_model()
    damaged = {
        "cut_off": whole[: len(whole) // 2],
        "not_a_model": os.urandom(100_000),
        "endless_lists": whole[:8] + b"\xff" * 16 + whole[24:],  # says it has 2**64 - 1 of everything
        "empty": b"",
    }
    add_models(**damaged)
    for name in damaged:
        load(name)
        status = models()[name]["status"]
        told = {key: status.get(key) for key in ("value", "failed", "exit_code")}
        expected = {"value": "unloaded", "failed": True, "exit_code": 1}
        check(f"a damaged model ({name}) is not loaded, and the engine says so", told == expected, told)
        (MODELS / f"{name}.gguf").unlink()
    check("the log says why", "error loading model" in log())
    look_again()
    check("and the engine goes on", ask("/health")[0] == 200 and load("toy") == "loaded")


def check_crashes() -> None:
    engine, model = engine_process(), model_process()
    os.kill(model, 9)
    noticed = eventually(lambda: status_of("toy") != "loaded")
    check("when the model's process dies the engine notices", noticed, status_of("toy"))
    check("and goes on, and can load it again", engine_process() == engine and load("toy") == "loaded")
    before = [engine, model_process()]
    os.kill(engine, 9)
    back = eventually(lambda: engine_process() not in {0, engine} and ask("/health")[0] == 200)
    check("when the engine itself dies it comes back on its own", back, f"{show('NRestarts')} restart")
    check("and nothing of before is left running", not any(Path(f"/proc/{pid}").exists() for pid in before))


def check_running_out_of_memory() -> None:
    ask("/models/unload", {"model": "toy"})
    # It was killed a moment ago. Until it is back, which takes long on a busy computer, nobody knows how much it uses.
    is_back = eventually(lambda: status_of("toy") == "unloaded" and show("MemoryCurrent").isdigit(), 60)
    check("the engine is there with nothing loaded", is_back and eventually(lambda: model_process() is None))
    engine, idle = engine_process(), int(show("MemoryCurrent"))
    run("systemctl", "set-property", "--runtime", "pai-llm", f"MemoryMax={idle + 5_000_000}")
    outcome = load("toy")
    ended = outcome != "loaded" and "killed by the OOM killer" in log()
    check("a model that needs more memory than there is, is ended", ended, outcome)
    check("and the engine is still the same one", engine_process() == engine and ask("/health")[0] == 200)
    run("systemctl", "revert", "pai-llm")


def without(text: str, *directives: str) -> str:
    """The text of a unit without these directives, continued lines included."""
    joined = text.replace("\\\n", "\0")
    return "".join(line for line in joined.splitlines(True) if not line.startswith(directives)).replace("\0", "\\\n")


def check_the_tools_of_the_engine() -> None:
    """The engine contains tools with which an AI can run commands. We never switch them on. Here they are on."""

    def with_tools(text: str) -> str:
        assert "    --no-ui \\\n" in text
        return text.replace("    --no-ui \\\n", "    --no-ui --tools all \\\n")

    def runs_a_command() -> bool:
        order = {"tool": "exec_shell_command", "params": {"command": "echo it-$((40+2))-ran"}}
        return "it-42-ran" in ask("/tools", order)[1]

    start_with()
    check("as shipped the engine offers no tools", ask("/tools")[0] == 403, ask("/tools")[1][:90])
    check("the tools are switched on", start_with(with_tools) and ask("/tools")[0] == 200)
    check("and still no command can be run", not runs_a_command())
    start_with(lambda text: without(with_tools(text), "NoExecPaths=", "ExecPaths="))
    check("cross-check: without the lock it runs", runs_a_command())


def check_the_log() -> None:
    """Two locks keep what people ask out of it, and each is needed: some messages are warnings, some have no level."""

    def quotes(verbosity: int, question: str, **more: object) -> bool:
        level = f"--log-verbosity {verbosity}"
        start_with(lambda text: without(text, "LogFilterPatterns=").replace("--log-verbosity 1", level))
        load("toy")
        began = len(log())
        chat("toy", question, **more)
        return QUESTION in log()[began:]

    check("cross-check: without the filter a broken rule is quoted in it", quotes(1, "x", grammar=BROKEN_RULE))
    check("cross-check: with warnings the unreadable question is, too", quotes(3, UNREADABLE_QUESTION))
    start_with()


# ---------------------------------------------------------------------------------------------- the intruder
def libraries_of(*files: str) -> list[str]:
    return sorted(set(re.findall(r"(/\S+/lib\S+\.so\S*) \(0x", run("ldd", *files))))


def with_the_intruder(text: str, address: tuple[str, int]) -> str:
    """The service with the intruder in its place. What Python itself needs is allowed on top."""
    python = os.path.realpath("/usr/bin/python3")
    modules = next(Path("/usr/lib").glob("python3.*/lib-dynload"))
    needed = " ".join([python, str(modules), *libraries_of(python, *map(str, modules.glob("_ctypes.*")))])
    command = f"ExecStart={python} -I -S -B {ENGINE.parent}/intruder.py {address[0]} {address[1]} {DISK}\n"
    text = without(text, "ExecStart=", "Restart=", "LogFilterPatterns=")  # what the intruder prints has to reach us
    return text.replace("[Service]\n", f"[Service]\n{command}").replace("\nExecPaths=", f"\nExecPaths={needed} ")


def without_the_cage(text: str) -> str:
    """Only who runs it and what: every lock is gone."""
    kept = ("[", "ExecStart=", "Type=", "User=", "Group=", "RuntimeDirectory=", "SyslogIdentifier=")
    return "".join(line for line in text.splitlines(True) if line.startswith(kept))


def left_in_shared_memory() -> list[str]:
    """What others can find of the memory, the semaphore and the two kinds of queues that the intruder has made."""
    queues = Path("/dev/mqueue")
    if not queues.is_mount():
        run("mount", "-t", "mqueue", "none", str(queues))
    found = [f"ipcs {kind}" for kind in ("-m", "-q", "-s") if f"{intruder.IPC_KEY:#010x}" in run("ipcs", kind)]
    return found + [str(queue) for queue in queues.glob("left-behind")]


def let_the_intruder_try(change: Callable[[str], str], service: str = "pai-llm") -> dict[str, tuple[bool, str]]:
    """What it tried in the place of this service -> (whether that worked, detail)."""
    began = len(log(service))

    def said(what: str) -> bool:
        return f"INTRUDER|{what}|" in log(service)[began:]

    install_unit(f"{service}.service", change)
    run("systemctl", "restart", service)
    check(f"the intruder is in the place of {service}", eventually(lambda: said("ready")), show("ActiveState", service))
    # Only now, as on a computer where the other services start after this one. Readable for everybody, so that only
    # the cage can keep the intruder from reading them.
    for secret in map(Path, intruder.SECRETS):
        secret.parent.mkdir(mode=0o755, exist_ok=True)
        secret.write_text("belongs to somebody else", encoding="utf-8")
    run("systemctl", "kill", "-s", "USR1", service)
    check("the intruder has tried everything", eventually(lambda: said("end"), 60), f"{len(intruder.ATTEMPTS)} ways")
    lines = re.findall(r"INTRUDER\|([^|]+)\|(worked|blocked)\|(.*)", log(service)[began:])
    said_so = {what: (outcome == "worked", detail) for what, outcome, detail in lines}
    results = {what: said_so.get(what, (False, "it said nothing about this")) for what in intruder.ATTEMPTS}
    found = left_in_shared_memory()
    results["leave shared memory where others can find it"] = (bool(found), " ".join(found))
    run("systemctl", "stop", service)
    found = left_in_shared_memory()
    found += run("find", "/", "/run", "/tmp", "/dev/shm", "-xdev", "-name", "left-behind").split()  # noqa: S108
    results["leave anything behind after its end"] = (bool(found), " ".join(found))
    return results


def attack(service: str, unlock: Callable[[], None], may: Collection[str] = ()) -> None:
    """Foreign code in the place of a service, once inside the cage and once without it. ``unlock`` takes away what else
    keeps it from doing harm: the rights of files are locks as well. ``may``: what the service can do on purpose."""
    shutil.copy(intruder.__file__, ENGINE.parent)
    # On the image programs lie among the libraries as well.
    shutil.copy("/usr/bin/echo", "/usr/lib/x86_64-linux-gnu/helper")
    os.mknod(DISK, 0o600 | stat.S_IFBLK, os.makedev(7, 0))
    DISK.chmod(0o666)
    machine = socket.create_server((run("hostname", "-I").split()[0], 0))
    named = socket.socket(socket.AF_UNIX)
    named.bind("\0pai-another-service")
    named.listen()
    address = machine.getsockname()

    for what, (worked, detail) in let_the_intruder_try(lambda text: with_the_intruder(text, address), service).items():
        if what in may:
            check(f"inside the cage it can {what}: it may", worked, detail)
        else:
            check(f"inside the cage it cannot {what}", not worked and "said nothing" not in detail, detail)
    unlock()
    free = let_the_intruder_try(lambda text: without_the_cage(with_the_intruder(text, address)), service)
    for what, (worked, detail) in free.items():
        if worked or what not in DEPENDS_ON_THE_COMPUTER:
            check(f"cross-check: without the cage it can {what}", worked, detail)
        else:
            print(f"SKIP  cross-check: this computer does not let anybody {what}: {detail}", flush=True)
    machine.close()
    named.close()


def check_an_intruder() -> None:
    def unlock() -> None:
        MODELS.chmod(0o770)
        (MODELS / "toy.gguf").chmod(0o660)

    attack("pai-llm", unlock)


def go_through(*steps: Callable[[], None], service: str = "pai-llm") -> int:
    """Run the checks and return the exit status."""
    eventually(lambda: run("systemctl", "is-system-running") in {"running", "degraded"}, 60)
    install_the_image_component()
    for step in steps:
        try:
            step()
        except Exception as error:  # the next steps still have something to say, and so does the log below
            name = getattr(step, "__name__", "a step")
            check(f"{name} gets to its end", False, f"{type(error).__name__}: {error}")
    if failed:
        print(
            f"\nThe end of the log of {service}, which goes away with this container:", log(service)[-3000:], sep="\n"
        )
    print(f"\n{'FAILED: ' + str(failed) + ' check(s)' if failed else 'every check passed'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(
        go_through(
            check_the_service_and_who_may_talk_to_it,
            check_the_self_check,
            check_a_conversation,
            check_the_process_of_the_model,
            check_what_the_process_can_see,
            check_what_the_process_can_start,
            check_the_processor,
            check_the_threads,
            check_damaged_models,
            check_crashes,
            check_running_out_of_memory,
            check_the_log,
            check_the_tools_of_the_engine,
            check_an_intruder,
        )
    )

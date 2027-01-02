"""Boots the ISO as it is and has the engine for AI models on it answer: the host's part of test_engine_iso.py.

The guest's part (engine_guest.py) and the toy model come on two more disks. Without a file system a disk is a file to
Linux, so a word on the kernel line can start the script straight from it, and nothing is added to the image.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from backend.core.helper import DEFAULT_TIMEOUT_SECONDS
from backend.llm.tasks import TASKS
from model_runtime.tests.toy_model import ANSWER, toy_model
from tests.end_to_end.boot_harness import (
    HARNESS_DIR,
    IN_CONTAINER_HARNESS,
    IN_CONTAINER_ISO,
    BootConfig,
    LineWatcher,
    StreamOutcome,
    bind_mount_option,
    hardened_run_prefix,
    require_a_real_run,
    stream_container,
)

GUEST_SCRIPT = Path(__file__).with_name("engine_guest.py")
MODEL = toy_model(more={"llama.context_length": 8192})  # room for the tasks with which the backend tries it
IN_CONTAINER_DISKS = "/disks"
# As for a normal start, but instead of the interface the machine starts the script and then switches itself off.
KERNEL_ARGS = (
    'boot=live components console=ttyS0 panic=-1 systemd.run="/usr/bin/python3 /dev/vda" '
    "systemd.run_success_action=poweroff-force systemd.run_failure_action=poweroff-force"
)
SECTOR_BYTES = 512
GIB = 1024**3
_FACT = re.compile(r"PAI-ENGINE\|(?P<name>[^|]+)\|(?P<value>.*?)\s*$")
_FITS = re.compile(
    r"toy fits: it needs 0\.1 GiB of memory, and (?P<free>\d+\.\d) GiB are free\. ?[^\n]*\n"
    r"This computer: (?P<memory>\d+\.\d) GiB of memory, (?P<processors>\d+) processors(?P<slow>, an old [\w ]+)?, "
    r"(no graphics card|graphics: .+ \(not used\))\.\n"
)

FIRST_ANSWER = "seconds until the store gave its first answer"  # the store starts for it, and reads the drive

# What the guest has to report. The parts for the processor depend on the processor; the test looks at them.
EXPECTED: dict[str, object] = {
    "models on the image": [],
    "answer": ANSWER,
    "answer to an unreadable question": 400,
    "question in the log": False,
    "processors left free": 1,
    "seen in /run": ["pai-llm", "systemd"],
    "seen in /var": ["lib", "tmp"],
    "seen in /var/lib": ["pai-models"],
    "reached from the machine": True,
    "network of the engine": ["lo"],
    "reached from the engine": "[Errno 101] Network is unreachable",
    "network of the model": ["lo"],
    "reached from the model": "[Errno 101] Network is unreachable",
    "discs that can be read": [[]],
    # It keeps to the form, and writes down the first thing that fits, whatever it is asked.
    "how the model did when it was tried": {"asked": len(TASKS), "kept": len(TASKS), "right": 0},
    "gate before anybody asks": [],
    "gate while somebody asks": [53, 443],
    "the name was asked for in the network": True,
    "a search without the internet": ["no-connection"],
    "gate afterwards": [],
    "compiled again at every start": [],
    "failed services": [],
    "end": True,
}


def disk_image(content: bytes, filler: bytes) -> bytes:
    """The content filled up to whole sectors, all a disk can hold: a script with line ends, a model with zeros."""
    return content + filler * (-len(content) % SECTOR_BYTES)


def write_disks(directory: Path) -> list[Path]:
    """The guest's /dev/vda and /dev/vdb."""
    script, model = directory / "script.img", directory / "model.img"
    script.write_bytes(disk_image(GUEST_SCRIPT.read_bytes(), b"\n"))
    model.write_bytes(disk_image(MODEL, b"\0"))
    # The emulator runs under an account of its own, and a test's temporary folder is closed to everybody else.
    directory.chmod(0o755)
    for disk in (script, model):
        disk.chmod(0o644)
    return [script, model]


def engine_boot_command(
    name: str, iso: Path, tag: str, config: BootConfig, disks: list[Path], processor: str
) -> list[str]:
    (directory,) = {disk.parent for disk in disks}
    return [
        *hardened_run_prefix(name),
        *bind_mount_option(iso, IN_CONTAINER_ISO),
        *bind_mount_option(HARNESS_DIR, IN_CONTAINER_HARNESS),
        *bind_mount_option(directory, IN_CONTAINER_DISKS),
        tag,
        "python3", f"{IN_CONTAINER_HARNESS}/container_boot.py", IN_CONTAINER_ISO,
        "--memory-mib", str(config.memory_mib), "--cpus", str(config.cpus), "--cpu", processor,
        "--ordinary-network",
        f"--kernel-args={KERNEL_ARGS}", f"--extra-kernel-args={config.extra_kernel_args}",
        *(f"--data-disk={IN_CONTAINER_DISKS}/{disk.name}" for disk in disks),
    ]  # fmt: skip


def boot_and_ask(iso: Path, config: BootConfig, *, tag: str, processor: str, directory: Path) -> StreamOutcome:
    """Boot the ISO on an imitated processor and let the guest's script do its work. ``directory`` is for the disks."""
    name = f"pai-e2e-engine-{uuid.uuid4().hex[:8]}"
    command = engine_boot_command(name, iso, tag, config, write_disks(directory), processor)
    outcome = stream_container(command, name, config.timeout_s, handler=LineWatcher(lambda line: "|end|" in line))
    require_a_real_run(outcome, "engine")
    return outcome


def read_facts(console: str) -> dict[str, Any]:
    """What the guest reported. A line that something else on the console cut in two counts as not reported."""
    facts = {}
    for line in console.splitlines():
        if match := _FACT.search(line):
            try:
                facts[match["name"]] = json.loads(match["value"])
            except json.JSONDecodeError:
                continue
    return facts


def engine_problems(facts: Mapping[str, Any]) -> list[str]:
    """Why the engine on the image does not count as working and locked in; empty when it does."""
    problems = [f"{name}: {facts[name]}" for name in ("broken", "log of the engine") if name in facts]
    for name, expected in EXPECTED.items():
        if name not in facts:
            problems.append(f"{name}: the guest did not report it")
        elif facts[name] != expected:
            problems.append(f"{name}: {facts[name]!r} instead of {expected!r}")
    return problems


def patience_problems(facts: Mapping[str, Any]) -> list[str]:
    """Whether the backend would have waited for the first answer of the store, which has to start for it. If not, a
    person on a computer as slow as this one would be told that the store does not answer."""
    seconds = facts.get(FIRST_ANSWER)
    if seconds is None:
        return [f"{FIRST_ANSWER}: the guest did not report it"]
    if seconds >= DEFAULT_TIMEOUT_SECONDS:
        return [f"{FIRST_ANSWER}: {seconds}, and the backend waits for {DEFAULT_TIMEOUT_SECONDS:.0f}"]
    return []


def fit_problems(facts: Mapping[str, Any]) -> list[str]:
    """What is wrong with the answer to the question whether the model fits. The backend cannot see /proc, where the
    machine says how much memory and what kind of processor it has; the script could, so the two are compared."""
    status, answer = facts.get("does the model fit") or (None, "the guest did not report it")
    if not (found := _FITS.fullmatch(answer)) or status != 0:
        return [f"does the model fit: {answer!r}, exit status {status}"]
    expected = {
        "memory": f"{facts['memory of the machine'] / GIB:.1f}",
        "processors": str(facts["processors"]),
        "slow": None if facts["fast processor"] else ", an old one that will answer slowly",
    }
    problems = [
        f"{name}: {found[name]!r} instead of {value!r}" for name, value in expected.items() if found[name] != value
    ]
    if not 0 < float(found["free"]) < float(found["memory"]):
        problems.append(f"free memory: {found['free']} of {found['memory']} GiB")
    return problems

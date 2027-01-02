"""Fast tests (no Docker, no QEMU) of the test of the engine on the image: its disks, its command and its verdict."""

from __future__ import annotations

import io
import json
import os
from collections.abc import Sequence
from pathlib import Path

import pytest

from backend.core.helper import DEFAULT_TIMEOUT_SECONDS
from model_runtime.manager.__main__ import describe
from model_runtime.manager.fit import judge
from model_runtime.manager.machine import Machine
from model_runtime.manager.model_build import ModelBuild
from model_runtime.manager.model_file import read_head
from tests.end_to_end import container_boot, engine_harness
from tests.end_to_end.boot_harness import BootConfig
from tests.end_to_end.engine_harness import (
    EXPECTED,
    FIRST_ANSWER,
    GIB,
    KERNEL_ARGS,
    MODEL,
    SECTOR_BYTES,
    engine_problems,
    fit_problems,
    patience_problems,
    read_facts,
)


def console(facts: dict[str, object]) -> str:
    """What the guest prints for these facts, between the lines of the kernel."""
    lines = [
        f"[   12.3] kernel says something\r\nPAI-ENGINE|{name}|{json.dumps(value)}\r" for name, value in facts.items()
    ]
    return "\n".join([*lines, "[   99.9] reboot: Power down\r\n"])


def test_a_guest_that_reports_all_that_is_expected_passes() -> None:
    assert engine_problems(read_facts(console(EXPECTED))) == []


@pytest.mark.parametrize("name", EXPECTED)
def test_every_fact_that_is_missing_or_different_is_named(name: str) -> None:
    without = {key: value for key, value in EXPECTED.items() if key != name}
    assert engine_problems(read_facts(console(without))) == [f"{name}: the guest did not report it"]
    (problem,) = engine_problems(read_facts(console({**EXPECTED, name: "something else"})))
    assert problem.startswith(f"{name}: 'something else' instead of ")


def test_an_engine_that_reaches_the_machine_is_a_failure() -> None:
    (problem,) = engine_problems({**EXPECTED, "reached from the model": True})
    assert "reached from the model: True" in problem


def test_a_console_without_any_report_is_a_failure_and_not_a_pass() -> None:
    assert len(engine_problems(read_facts("[ 1.0] Linux version 6.12\n"))) == len(EXPECTED)


def test_what_broke_in_the_guest_comes_first() -> None:
    problems = engine_problems({"broken": ["TimeoutError: the engine does not answer"], "end": True})
    assert problems[0] == "broken: ['TimeoutError: the engine does not answer']"


def test_a_line_that_was_cut_in_two_is_not_guessed() -> None:
    cut = console(EXPECTED).replace('"Hello, I am', '"Hello, [   13.1] usb 1-1: new device\nI am')
    assert engine_problems(read_facts(cut)) == ["answer: the guest did not report it"]


def test_a_first_answer_for_which_the_backend_would_not_wait_is_a_failure() -> None:
    assert patience_problems(read_facts(console({FIRST_ANSWER: DEFAULT_TIMEOUT_SECONDS - 0.1}))) == []
    (late,) = patience_problems(read_facts(console({FIRST_ANSWER: DEFAULT_TIMEOUT_SECONDS})))
    assert late.endswith(f"{DEFAULT_TIMEOUT_SECONDS}, and the backend waits for {DEFAULT_TIMEOUT_SECONDS:.0f}")
    assert patience_problems({}) == [f"{FIRST_ANSWER}: the guest did not report it"]
    assert f'report("{FIRST_ANSWER}", ' in engine_harness.GUEST_SCRIPT.read_text(encoding="utf-8")


def fit_facts(machine: Machine, *, fast: bool = True, status: int = 0) -> dict[str, object]:
    """What the guest reports when the backend's code gives its real answer about the toy model."""
    answer = judge(ModelBuild.of(read_head(io.BytesIO(MODEL))), machine).in_words("toy")
    return {
        "does the model fit": [status, f"{answer}\n{describe(machine)}\n"],
        "memory of the machine": machine.memory,
        "processors": machine.processors,
        "fast processor": fast,
    }


MACHINE = Machine(memory=2 * GIB, available=GIB, processors=2, generation=3, graphics=("QEMU",))


def test_an_answer_that_agrees_with_the_machine_passes() -> None:
    assert fit_problems(fit_facts(MACHINE)) == []
    old = Machine(memory=2 * GIB, available=GIB, processors=2, generation=1, graphics=())
    assert fit_problems(fit_facts(old, fast=False)) == []


@pytest.mark.parametrize(
    ("facts", "problem"),
    [
        ({}, "did not report it"),
        (fit_facts(MACHINE, status=1), "exit status 1"),
        (
            fit_facts(MACHINE) | {"does the model fit": [1, "This computer does not say how much memory it has.\n"]},
            "does not say",
        ),
        (fit_facts(MACHINE, fast=False), "slow"),
        (fit_facts(MACHINE) | {"memory of the machine": 4 * GIB}, "memory: '2.0' instead of '4.0'"),
        (fit_facts(MACHINE) | {"processors": 3}, "processors: '2' instead of '3'"),
        (fit_facts(Machine(GIB, 2 * GIB, 2, 3, ())), "free memory"),
    ],
)
def test_an_answer_that_does_not_agree_with_the_machine_is_a_failure(facts: dict[str, object], problem: str) -> None:
    (found,) = fit_problems(facts)
    assert problem in found


def test_the_disks_are_whole_sectors_and_start_with_what_they_carry(tmp_path: Path) -> None:
    script, model = engine_harness.write_disks(tmp_path)
    assert script.stat().st_size % SECTOR_BYTES == model.stat().st_size % SECTOR_BYTES == 0
    source = engine_harness.GUEST_SCRIPT.read_bytes()
    assert script.read_bytes().startswith(source)
    compile(script.read_bytes(), "the disk as python reads it", "exec")  # the filler must not break the script
    assert model.read_bytes().startswith(MODEL)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_the_emulator_which_runs_under_another_account_can_open_the_disks(tmp_path: Path) -> None:
    folder = tmp_path / "closed"
    folder.mkdir(mode=0o700)
    disks = engine_harness.write_disks(folder)
    assert folder.stat().st_mode & 0o005 == 0o005 and all(disk.stat().st_mode & 0o004 for disk in disks)


def test_the_command_reaches_qemu_with_the_processor_the_disks_and_the_words_that_start_the_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = BootConfig(memory_mib=2048, cpus=3, extra_kernel_args="loglevel=7")
    disks = engine_harness.write_disks(tmp_path)
    command = engine_harness.engine_boot_command("name", tmp_path / "x.iso", "tag", config, disks, "core2duo")
    executed: list[Sequence[str]] = []
    monkeypatch.setattr(container_boot, "list_iso_files", lambda _iso: ["/live/vmlinuz", "/live/initrd.img"])
    monkeypatch.setattr(container_boot, "extract_iso_file", lambda *_args: None)
    monkeypatch.setattr(container_boot.os, "execvp", lambda _name, argv: executed.append(argv))
    container_boot.main(command[command.index("tag") + 3 :])
    (qemu,) = executed
    assert qemu[qemu.index("-cpu") + 1] == "core2duo"
    assert qemu[qemu.index("-netdev") + 1] == "user,id=net0", "or the machine is not told of a name server"
    assert qemu[qemu.index("-append") + 1] == f"{KERNEL_ARGS} loglevel=7"
    drives = [qemu[index + 1] for index, word in enumerate(qemu) if word == "-drive"]
    assert [drive.split(",")[0] for drive in drives[1:]] == ["file=/disks/script.img", "file=/disks/model.img"]
    assert all("readonly=on" in drive for drive in drives)
    assert "pai.selfcheck" not in KERNEL_ARGS, "the self-check would switch the machine off before the script is done"

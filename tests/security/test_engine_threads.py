"""How many threads the engine for AI models calculates with (os/llm, the generator pai-llm-threads): the real script in
front of made-up processors. Why one processor has to stay free is written in the script."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.bash_support import find_working_bash

REPO = Path(__file__).resolve().parents[2]
GENERATORS = "usr/lib/systemd/system-generators"
SCRIPT = REPO / "os/llm/rootfs" / GENERATORS / "pai-llm-threads"
BASH = find_working_bash()


def written(base: Path, *shared: str) -> str | None:
    """What it adds to the service on a machine with these processors. ``shared``: for each, which ones are on its core,
    as Linux says it."""
    for number, who in enumerate(shared):
        topology = base / f"sys/devices/system/cpu/cpu{number}/topology"
        topology.mkdir(parents=True)
        (topology / "core_cpus_list").write_text(f"{who}\n", encoding="ascii", newline="\n")
    (base / "sys/devices/system/cpu/cpufreq").mkdir(parents=True, exist_ok=True)  # there are other folders beside them
    folders = [base / name for name in ("normal", "early", "late")]
    for folder in folders:
        folder.mkdir()
    assert BASH is not None
    environment = {"PATH": "/usr/bin:/bin", "PAI_SYS": (base / "sys").as_posix()}
    command = [BASH, SCRIPT.as_posix(), *(folder.as_posix() for folder in folders)]
    done = subprocess.run(command, capture_output=True, text=True, check=False, env=environment)  # noqa: S603
    assert (done.returncode, done.stderr) == (0, "")
    files = [path for folder in folders for path in folder.rglob("*") if path.is_file()]
    if not files:
        return None
    assert files == [base / "normal/pai-llm.service.d/threads.conf"]
    return files[0].read_text(encoding="ascii")


@pytest.mark.skipif(BASH is None, reason="no working bash on this machine")
@pytest.mark.parametrize(
    ("shared", "threads"),
    [
        (["0", "1", "2", "3"], 3),
        (["0", "1"], 1),
        ([str(number) for number in range(16)], 15),
        (["0"], None),  # the only one there is
        (["0,2", "1,3", "0,2", "1,3"], None),  # two on each core: the engine takes one of both
        (["0-1", "0-1", "2", "3"], None),  # some do, some do not
    ],
    ids=["four", "two", "sixteen", "one", "shared", "mixed"],
)
def test_one_processor_stays_free_where_the_engine_would_take_all(
    tmp_path: Path, shared: list[str], threads: int | None
) -> None:
    expected = None if threads is None else f"[Service]\nEnvironment=LLAMA_ARG_THREADS={threads}\n"
    assert written(tmp_path, *shared) == expected


def test_no_other_program_adds_something_to_a_service_unseen() -> None:
    """What a generator writes is not in the units that test_systemd_units.py looks at."""
    kinds = ("system-generators", "system-environment-generators")
    found = [path for kind in kinds for path in REPO.glob(f"os/**/{kind}/*")]
    assert found == [SCRIPT]

"""Boots the built ISO and has the engine for AI models on it answer, on a new and on an old processor (both imitated).

A model is loaded and gives its answer word for word, and from inside the engine's network nothing can be reached, not
even this machine's own address. The backend's code is asked whether the model fits, from where the backend runs. The
model store has to read the drive in the time the backend gives it, and no program may have to be compiled at its start.

Slow (minutes for each processor) and needs Docker plus an ISO:

    python -m pytest tests/end_to_end/test_engine_iso.py -m e2e

It skips, with the reason, when Docker or an ISO is missing. How to read a failure: docs/development/BOOT_TESTING.md.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from tests.end_to_end.boot_harness import (
    BootConfig,
    BootEnvironmentError,
    ConfigError,
    IsoNotFoundError,
    docker_unavailable_reason,
    ensure_image,
    locate_iso,
    printable_console_text,
)
from tests.end_to_end.engine_harness import boot_and_ask, engine_problems, fit_problems, patience_problems, read_facts

pytestmark = pytest.mark.e2e

TAIL_LINES = 40


@pytest.mark.parametrize("processor", ["max", "core2duo"])  # all that QEMU can imitate, and a processor from 2006
def test_the_engine_on_the_image_answers_and_has_no_way_out(processor: str, tmp_path: Path) -> None:
    if reason := docker_unavailable_reason():
        pytest.skip(f"cannot run the engine test: {reason}")
    try:
        iso, config = locate_iso(), BootConfig.from_env(os.environ)
        outcome = boot_and_ask(iso, config, tag=ensure_image(), processor=processor, directory=tmp_path)
    except IsoNotFoundError as error:
        pytest.skip(str(error))
    except (BootEnvironmentError, ConfigError) as error:
        pytest.fail(f"cannot run the engine test: {error}", pytrace=False)

    log = Path(tempfile.gettempdir()) / f"pai-e2e-last-engine-boot-{processor}.log"
    console = printable_console_text(outcome.output)
    log.write_text(console, encoding="utf-8", newline="\n")
    facts = read_facts(console)
    print(f"console log: {log}", *(f"{name}: {value}" for name, value in facts.items()), sep="\n  ")

    problems = engine_problems(facts) + fit_problems(facts) + patience_problems(facts)
    if outcome.timed_out:
        problems.insert(0, "the boot timed out before the guest was done (see PAI_BOOT_TIMEOUT)")
    parts = facts.get("part for the processor")
    if not (parts == ["x64"] if processor == "core2duo" else parts and len(parts) == 1 and parts != ["x64"]):
        problems.append(f"the engine took {parts} for the processor {facts.get('processor')!r}")
    if problems:
        tail = "\n".join(console.splitlines()[-TAIL_LINES:])
        pytest.fail("\n".join(["the engine on the image does not pass:", *problems, "", tail]), pytrace=False)
